"""
lstm/lstm_model.py  (v2 — checkpoint resume + Windows compatible)
PyTorch LSTM with:
  - saves checkpoint every 10 epochs
  - resumes automatically after any interruption
  - works on Windows and Linux
  - self-attention over timesteps
"""

import logging
import os
import numpy as np
import pandas as pd
from pathlib import Path
from typing import Tuple, Optional, List, Dict

logger = logging.getLogger(__name__)

SEQUENCE_FEATURES = [
    "sentiment_score", "sentiment_conf", "direction_enc",
    "impact_weight",   "category_weight", "surprise",
    "session_enc",     "wick_ratio",      "body_ratio",
    "pattern_enc",     "impact_score",
]

N_FEATURES   = len(SEQUENCE_FEATURES)
SEQUENCE_LEN = 10
N_CLASSES    = 3


class ForexLSTM:

    def __init__(self, settings,
                 hidden_size:  int   = 64,
                 num_layers:   int   = 2,
                 dropout:      float = 0.3,
                 sequence_len: int   = SEQUENCE_LEN):
        self.settings     = settings
        self.hidden_size  = hidden_size
        self.num_layers   = num_layers
        self.dropout      = dropout
        self.seq_len      = sequence_len
        self.model        = None
        self.scaler       = None
        self._loaded      = False

        from utils.platform import models_dir
        self.model_path  = str(models_dir() / "lstm_v1.pt")
        self.scaler_path = str(models_dir() / "lstm_scaler.pkl")

    def train(self, epochs: int = 50, batch_size: int = 32, lr: float = 1e-3,
              checkpoint_every: int = 10, force_restart: bool = False) -> dict:
        try:
            import torch
            import torch.nn as nn
            from torch.utils.data import DataLoader, TensorDataset
        except ImportError:
            logger.error("PyTorch not installed: pip install torch")
            return {}

        from checkpoints.checkpoint_manager import CheckpointManager
        ckpt = CheckpointManager("lstm", checkpoint_every=checkpoint_every)

        if not force_restart and ckpt.already_trained_today():
            logger.info("LSTM already trained today — skipping")
            return {}

        X, y = self._load_sequences()
        if X is None:
            logger.error("Not enough data — collect more events first")
            return {}

        logger.info(f"LSTM training: {X.shape[0]} sequences")

        from sklearn.preprocessing import StandardScaler
        import pickle
        flat = X.reshape(-1, N_FEATURES)
        self.scaler = StandardScaler().fit(flat)
        X_scaled = self.scaler.transform(flat).reshape(X.shape)

        with open(self.scaler_path, "wb") as f:
            pickle.dump(self.scaler, f)

        split   = int(0.8 * len(X_scaled))
        X_train = torch.FloatTensor(X_scaled[:split])
        y_train = torch.LongTensor(y[:split])
        X_val   = torch.FloatTensor(X_scaled[split:])
        y_val   = torch.LongTensor(y[split:])

        train_dl = DataLoader(TensorDataset(X_train, y_train),
                              batch_size=batch_size, shuffle=True)
        val_dl   = DataLoader(TensorDataset(X_val, y_val), batch_size=batch_size)

        self.model = _build_model(N_FEATURES, self.hidden_size,
                                  self.num_layers, N_CLASSES, self.dropout)
        optimizer  = torch.optim.Adam(self.model.parameters(), lr=lr, weight_decay=1e-4)
        scheduler  = torch.optim.lr_scheduler.ReduceLROnPlateau(optimizer, patience=5, factor=0.5)
        criterion  = nn.CrossEntropyLoss()
        device     = torch.device("cuda" if torch.cuda.is_available() else "cpu")
        logger.info(f"Device: {device}")
        self.model.to(device)

        start_epoch   = 0
        best_val_loss = float("inf")
        history       = {"train_loss": [], "val_loss": [], "val_acc": []}

        # ── Resume from checkpoint ────────────────────────────
        if not force_restart:
            state = ckpt.load()
            if state:
                self.model.load_state_dict(state["model_state"])
                optimizer.load_state_dict(state["optimizer_state"])
                best_val_loss = state["best_loss"]
                start_epoch   = state["epoch"] + 1
                history       = state.get("history", history)
                self.model.to(device)
                logger.info(f"Resumed from epoch {start_epoch}/{epochs}")

        # ── Training loop ─────────────────────────────────────
        for epoch in range(start_epoch, epochs):
            self.model.train()
            train_loss = 0.0
            for X_b, y_b in train_dl:
                X_b, y_b = X_b.to(device), y_b.to(device)
                optimizer.zero_grad()
                loss = criterion(self.model(X_b), y_b)
                loss.backward()
                nn.utils.clip_grad_norm_(self.model.parameters(), 1.0)
                optimizer.step()
                train_loss += loss.item()
            train_loss /= len(train_dl)

            self.model.eval()
            val_loss, correct, total = 0.0, 0, 0
            with torch.no_grad():
                for X_b, y_b in val_dl:
                    X_b, y_b = X_b.to(device), y_b.to(device)
                    out  = self.model(X_b)
                    val_loss += criterion(out, y_b).item()
                    correct  += (out.argmax(1) == y_b).sum().item()
                    total    += y_b.size(0)
            val_loss /= len(val_dl)
            val_acc   = correct / total if total > 0 else 0

            scheduler.step(val_loss)
            history["train_loss"].append(round(train_loss, 4))
            history["val_loss"].append(round(val_loss,   4))
            history["val_acc"].append(round(val_acc,     4))

            if val_loss < best_val_loss:
                best_val_loss = val_loss
                ckpt.save_best(self.model, epoch, val_loss)

            # Save checkpoint every N epochs
            ckpt.save(epoch=epoch, model=self.model, optimizer=optimizer,
                      best_loss=best_val_loss, history=history, total_epochs=epochs)

            if (epoch + 1) % 10 == 0:
                logger.info(f"  Epoch {epoch+1:3d}/{epochs} | "
                            f"train={train_loss:.4f} val={val_loss:.4f} acc={val_acc:.1%}")

        ckpt.mark_complete(epochs - 1, best_val_loss)
        logger.info(f"Training complete — best val_loss: {best_val_loss:.4f}")
        return history

    def predict(self, recent_events: List[dict]) -> dict:
        try:
            import torch
        except ImportError:
            return self._null()
        if not self._loaded:
            self._load_model()
        if self.model is None:
            return self._null()

        features = self._events_to_features(recent_events)
        if len(features) == 0:
            return self._null()

        if len(features) < self.seq_len:
            pad = np.zeros((self.seq_len - len(features), N_FEATURES))
            features = np.vstack([pad, features])
        else:
            features = features[-self.seq_len:]

        if self.scaler:
            features = self.scaler.transform(features)

        X = torch.FloatTensor(features).unsqueeze(0)
        self.model.eval()
        with torch.no_grad():
            probs = torch.softmax(self.model(X), dim=1)[0].numpy()

        labels = ["rejection", "neutral", "confirmation"]
        return {
            "outcome":      labels[int(np.argmax(probs))],
            "probability":  round(float(np.max(probs)), 4),
            "confidence":   round(float(np.max(probs)), 4),
            "class_probs":  {l: round(float(p), 4) for l, p in zip(labels, probs)},
            "bullish_prob": round(float(probs[2]), 4),
            "bearish_prob": round(float(probs[0]), 4),
            "source":       "lstm",
        }

    def _load_model(self):
        try:
            import torch, pickle
            if not os.path.exists(self.model_path):
                return
            self.model = _build_model(N_FEATURES, self.hidden_size,
                                      self.num_layers, N_CLASSES, self.dropout)
            self.model.load_state_dict(torch.load(self.model_path, map_location="cpu"))
            self.model.eval()
            if os.path.exists(self.scaler_path):
                with open(self.scaler_path, "rb") as f:
                    self.scaler = pickle.load(f)
            self._loaded = True
        except Exception as e:
            logger.error(f"LSTM load failed: {e}")

    def _load_sequences(self):
        try:
            from features.feature_builder import FeatureBuilder
            df = FeatureBuilder(self.settings).build_dataset(min_events=self.seq_len + 5)
        except Exception as e:
            logger.error(f"Dataset: {e}"); return None, None
        if df is None or len(df) < self.seq_len + 5:
            return None, None
        vals   = df[SEQUENCE_FEATURES].fillna(0).values
        target = (df["outcome"].fillna(0) + 1).astype(int).values
        X, y   = [], []
        for i in range(len(vals) - self.seq_len):
            X.append(vals[i: i + self.seq_len])
            y.append(target[i + self.seq_len])
        return np.array(X, dtype=np.float32), np.array(y, dtype=np.int64)

    def _events_to_features(self, events):
        try:
            from features.feature_builder import FeatureBuilder
            builder = FeatureBuilder(self.settings)
            rows = [[builder.build_from_row(e).get(c, 0.0) for c in SEQUENCE_FEATURES]
                    for e in events]
            return np.array(rows, dtype=np.float32)
        except Exception as e:
            logger.error(f"Features: {e}"); return np.array([])

    def _null(self):
        return {"outcome":"neutral","probability":0.33,"confidence":0.33,
                "class_probs":{"rejection":0.33,"neutral":0.34,"confirmation":0.33},
                "bullish_prob":0.33,"bearish_prob":0.33,"source":"null"}


def _build_model(input_size, hidden_size, num_layers, num_classes, dropout):
    import torch, torch.nn as nn
    class LSTMNet(nn.Module):
        def __init__(self):
            super().__init__()
            self.lstm      = nn.LSTM(input_size, hidden_size, num_layers,
                                     dropout=dropout if num_layers > 1 else 0,
                                     batch_first=True)
            self.attention = nn.Linear(hidden_size, 1)
            self.norm      = nn.LayerNorm(hidden_size)
            self.dropout   = nn.Dropout(dropout)
            self.fc = nn.Sequential(
                nn.Linear(hidden_size, hidden_size // 2), nn.ReLU(),
                nn.Dropout(dropout), nn.Linear(hidden_size // 2, num_classes))
        def forward(self, x):
            out, _ = self.lstm(x)
            w      = torch.softmax(self.attention(out), dim=1)
            return self.fc(self.dropout(self.norm((out * w).sum(dim=1))))
    return LSTMNet()
