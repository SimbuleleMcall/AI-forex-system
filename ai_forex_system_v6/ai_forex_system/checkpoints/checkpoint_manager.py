"""
checkpoints/checkpoint_manager.py
Saves and restores training state so training resumes after
any interruption — power cut, reboot, crash, Ctrl+C.

Works identically on Windows and Linux.

Usage:
    mgr = CheckpointManager("lstm")

    # In training loop:
    mgr.save(epoch=10, model=model, optimizer=optimizer,
              best_loss=0.42, history=history)

    # On startup:
    state = mgr.load()
    if state:
        model.load_state_dict(state["model_state"])
        start_epoch = state["epoch"] + 1
"""

import os
import json
import logging
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional, Dict, Any

logger = logging.getLogger(__name__)


class CheckpointManager:

    def __init__(self, name: str, checkpoint_every: int = 10):
        """
        Args:
            name:             model name, e.g. "lstm" or "xgboost"
            checkpoint_every: save checkpoint every N epochs
        """
        self.name              = name
        self.checkpoint_every  = checkpoint_every

        # Use pathlib so paths work on both Windows and Linux
        from utils.platform import checkpoints_dir, models_dir
        self.checkpoint_dir  = checkpoints_dir()
        self.models_dir      = models_dir()

        self.checkpoint_path = self.checkpoint_dir / f"{name}_checkpoint.pt"
        self.progress_path   = self.checkpoint_dir / f"{name}_progress.json"
        self.best_model_path = self.models_dir     / f"{name}_v1.pt"
        self.backup_path     = self.checkpoint_dir / f"{name}_checkpoint_backup.pt"

    # ── Save ──────────────────────────────────────────────────

    def save(
        self,
        epoch:         int,
        model:         Any,
        optimizer:     Any,
        best_loss:     float,
        history:       Dict,
        total_epochs:  int = 0,
        extra:         Dict = None,
    ):
        """
        Save a training checkpoint.
        Called every checkpoint_every epochs from the training loop.
        """
        if epoch % self.checkpoint_every != 0:
            return

        try:
            import torch

            # Write to a temp file first, then rename atomically.
            # This prevents a half-written checkpoint if power cuts mid-save.
            tmp_path = self.checkpoint_path.with_suffix(".tmp")

            torch.save({
                "epoch":           epoch,
                "total_epochs":    total_epochs,
                "model_state":     model.state_dict(),
                "optimizer_state": optimizer.state_dict(),
                "best_loss":       best_loss,
                "history":         history,
                "saved_at":        datetime.now(timezone.utc).isoformat(),
                "extra":           extra or {},
            }, tmp_path)

            # Atomic rename — safe on both Windows and Linux
            if self.checkpoint_path.exists():
                shutil.copy2(self.checkpoint_path, self.backup_path)
            tmp_path.replace(self.checkpoint_path)

            self._write_progress({
                "epoch":        epoch,
                "total_epochs": total_epochs,
                "best_loss":    best_loss,
                "completed":    False,
                "updated_at":   datetime.now(timezone.utc).isoformat(),
            })

            logger.info(f"[Checkpoint] Saved epoch {epoch}/{total_epochs} "
                        f"(loss={best_loss:.4f})")

        except Exception as e:
            logger.error(f"[Checkpoint] Save failed: {e}")

    def save_best(self, model: Any, epoch: int, val_loss: float):
        """Save the best model seen so far (called when val_loss improves)."""
        try:
            import torch
            torch.save(model.state_dict(), self.best_model_path)
            logger.info(f"[Checkpoint] New best model saved "
                        f"(epoch {epoch}, loss={val_loss:.4f})")
        except Exception as e:
            logger.error(f"[Checkpoint] Best model save failed: {e}")

    # ── Load ──────────────────────────────────────────────────

    def load(self) -> Optional[Dict]:
        """
        Load the most recent checkpoint.
        Returns None if no checkpoint exists (start fresh).
        """
        if not self.checkpoint_path.exists():
            # Try backup
            if self.backup_path.exists():
                logger.warning("[Checkpoint] Main checkpoint missing — trying backup")
                try:
                    shutil.copy2(self.backup_path, self.checkpoint_path)
                except Exception:
                    return None
            else:
                logger.info(f"[Checkpoint] No checkpoint found — starting fresh")
                return None

        try:
            import torch
            state = torch.load(
                self.checkpoint_path,
                map_location="cpu",   # always load to CPU first (safe on any machine)
            )
            epoch = state.get("epoch", 0)
            total = state.get("total_epochs", "?")
            loss  = state.get("best_loss", "?")
            saved = state.get("saved_at", "unknown")
            logger.info(
                f"[Checkpoint] Resuming from epoch {epoch}/{total} "
                f"(best_loss={loss}, saved={saved})"
            )
            return state
        except Exception as e:
            logger.error(f"[Checkpoint] Load failed: {e} — starting fresh")
            self._delete_corrupt_checkpoint()
            return None

    # ── Completion ────────────────────────────────────────────

    def mark_complete(self, final_epoch: int, final_loss: float):
        """Mark training as fully complete. Cleans up checkpoint files."""
        self._write_progress({
            "epoch":        final_epoch,
            "best_loss":    final_loss,
            "completed":    True,
            "completed_at": datetime.now(timezone.utc).isoformat(),
        })
        # Delete checkpoint — next run starts fresh
        for p in [self.checkpoint_path, self.backup_path]:
            try:
                if p.exists():
                    p.unlink()
            except Exception:
                pass
        logger.info(f"[Checkpoint] Training complete — checkpoint cleaned up")

    def is_complete(self) -> bool:
        """True if training already completed successfully."""
        prog = self._read_progress()
        return prog.get("completed", False)

    def already_trained_today(self) -> bool:
        """True if training completed successfully today."""
        prog = self._read_progress()
        if not prog.get("completed", False):
            return False
        completed_at = prog.get("completed_at", "")
        if not completed_at:
            return False
        try:
            dt = datetime.fromisoformat(completed_at)
            return dt.date() == datetime.now(timezone.utc).date()
        except Exception:
            return False

    def get_resume_epoch(self) -> int:
        """Return the epoch to resume from (0 = start fresh)."""
        state = self.load()
        if state is None:
            return 0
        return state.get("epoch", 0) + 1

    # ── XGBoost (no epochs — just flag complete/not) ──────────

    def mark_xgb_complete(self):
        self._write_progress({
            "completed":    True,
            "completed_at": datetime.now(timezone.utc).isoformat(),
            "model":        "xgboost",
        })

    def xgb_trained_today(self) -> bool:
        return self.already_trained_today()

    # ── Helpers ───────────────────────────────────────────────

    def _write_progress(self, data: dict):
        try:
            tmp = self.progress_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, indent=2))
            tmp.replace(self.progress_path)
        except Exception as e:
            logger.error(f"[Checkpoint] Progress write failed: {e}")

    def _read_progress(self) -> dict:
        try:
            if self.progress_path.exists():
                return json.loads(self.progress_path.read_text())
        except Exception:
            pass
        return {}

    def _delete_corrupt_checkpoint(self):
        for p in [self.checkpoint_path, self.backup_path]:
            try:
                if p.exists():
                    p.rename(p.with_suffix(".corrupt"))
                    logger.warning(f"[Checkpoint] Moved corrupt file to {p.with_suffix('.corrupt')}")
            except Exception:
                pass

    def status(self) -> dict:
        prog = self._read_progress()
        return {
            "name":              self.name,
            "checkpoint_exists": self.checkpoint_path.exists(),
            "best_model_exists": self.best_model_path.exists(),
            "completed":         prog.get("completed", False),
            "last_epoch":        prog.get("epoch", 0),
            "best_loss":         prog.get("best_loss", None),
            "completed_at":      prog.get("completed_at", None),
        }
