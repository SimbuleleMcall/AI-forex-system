"""
prediction/predict.py
Loads the trained XGBoost model and generates trade probability predictions.
"""

import logging
import pickle
import os
import numpy as np
from typing import Dict, Optional

logger = logging.getLogger(__name__)

FEATURE_COLS = [
    "sentiment_score", "sentiment_conf", "direction_enc",
    "impact_weight",   "category_weight", "surprise",
    "session_enc",     "wick_ratio",      "body_ratio",
    "pattern_enc",     "impact_score",
]

OUTCOME_MAP = {0: "rejection", 1: "neutral", 2: "confirmation"}


class PredictionEngine:
    def __init__(self, settings):
        self.model_file = settings.MODEL_FILE
        self._model     = None
        self._load()

    def _load(self):
        if not os.path.exists(self.model_file):
            logger.warning(f"No model found at {self.model_file} — train first")
            return
        try:
            with open(self.model_file, "rb") as f:
                bundle       = pickle.load(f)
                self._model  = bundle["model"]
                logger.info(f"Model loaded (trained: {bundle.get('trained_at', 'unknown')})")
        except Exception as e:
            logger.error(f"Model load failed: {e}")

    def predict(self, features: Dict) -> Dict:
        """
        Given a feature dict, return a prediction dict.

        Returns:
            {
                "outcome":       str,    # "confirmation" / "neutral" / "rejection"
                "probability":   float,  # probability of predicted class
                "confidence":    float,  # max class probability
                "class_probs":   dict,   # {rejection, neutral, confirmation} probs
                "bullish_prob":  float,  # probability of bullish continuation
                "bearish_prob":  float,  # probability of bearish continuation
            }
        """
        if not self._model:
            return self._heuristic_prediction(features)

        X = np.array([[features.get(col, 0.0) for col in FEATURE_COLS]])

        probs      = self._model.predict_proba(X)[0]
        pred_class = int(np.argmax(probs))
        confidence = float(np.max(probs))

        class_probs = {
            "rejection":    round(float(probs[0]), 4),
            "neutral":      round(float(probs[1]), 4),
            "confirmation": round(float(probs[2]), 4),
        }

        # Direction-aware: combine with sentiment
        direction = features.get("direction_enc", 0)
        if direction > 0:  # bullish sentiment
            bullish_prob = class_probs["confirmation"]
            bearish_prob = class_probs["rejection"]
        elif direction < 0:  # bearish sentiment
            bullish_prob = class_probs["rejection"]
            bearish_prob = class_probs["confirmation"]
        else:
            bullish_prob = bearish_prob = 0.33

        return {
            "outcome":      OUTCOME_MAP[pred_class],
            "probability":  round(confidence, 4),
            "confidence":   round(confidence, 4),
            "class_probs":  class_probs,
            "bullish_prob": round(bullish_prob, 4),
            "bearish_prob": round(bearish_prob, 4),
        }

    def _heuristic_prediction(self, features: Dict) -> Dict:
        """
        Fallback: rule-based prediction when no ML model is available.
        Based on the ImpactScore formula from research notes.
        """
        sentiment  = features.get("sentiment_score",  0.0)
        confidence = features.get("sentiment_conf",   0.5)
        impact     = features.get("impact_weight",    5.0) / 10.0
        surprise   = min(abs(features.get("surprise", 0.0)), 5.0) / 5.0
        pattern    = features.get("pattern_enc",      0.0)

        # Raw signal: combine all factors
        signal = abs(sentiment) * confidence * impact * (0.5 + 0.5 * surprise)
        signal = min(signal, 1.0)

        # Pattern alignment
        direction_enc = features.get("direction_enc", 0)
        aligned = (direction_enc > 0 and pattern > 0) or (direction_enc < 0 and pattern < 0)

        if aligned:
            prob_confirmation = round(0.4 + 0.4 * signal, 4)
        else:
            prob_confirmation = round(0.2 + 0.2 * signal, 4)

        prob_rejection = round(1.0 - prob_confirmation - 0.2, 4)
        prob_neutral   = round(1.0 - prob_confirmation - prob_rejection, 4)

        pred = max(
            [("confirmation", prob_confirmation),
             ("rejection",    prob_rejection),
             ("neutral",      prob_neutral)],
            key=lambda x: x[1]
        )

        return {
            "outcome":      pred[0],
            "probability":  pred[1],
            "confidence":   pred[1],
            "class_probs":  {"confirmation": prob_confirmation,
                             "rejection":    prob_rejection,
                             "neutral":      prob_neutral},
            "bullish_prob": prob_confirmation if direction_enc > 0 else prob_rejection,
            "bearish_prob": prob_confirmation if direction_enc < 0 else prob_rejection,
            "source":       "heuristic",
        }
