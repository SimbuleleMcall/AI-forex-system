"""
lstm/ensemble.py
Combines XGBoost and LSTM predictions into a single weighted signal.

XGBoost: good at single-event feature importance
LSTM:    good at sequential patterns across events

Together they are stronger than either alone.
"""

import logging
from typing import Dict, List, Optional

logger = logging.getLogger(__name__)


class EnsemblePredictor:
    """
    Weighted ensemble of XGBoost + LSTM predictions.

    Default weights:
      - LSTM:    0.55  (stronger when sequence data is available)
      - XGBoost: 0.45

    Weights auto-adjust based on model confidence and data availability.
    """

    def __init__(self, settings,
                 lstm_weight:    float = 0.55,
                 xgb_weight:     float = 0.45,
                 min_seq_events: int   = 5):
        self.settings       = settings
        self.lstm_weight    = lstm_weight
        self.xgb_weight     = xgb_weight
        self.min_seq_events = min_seq_events

        # Lazy-load models
        self._xgb  = None
        self._lstm = None

    def _get_xgb(self):
        if self._xgb is None:
            from prediction.predict import PredictionEngine
            self._xgb = PredictionEngine(self.settings)
        return self._xgb

    def _get_lstm(self):
        if self._lstm is None:
            from lstm.lstm_model import ForexLSTM
            self._lstm = ForexLSTM(self.settings)
        return self._lstm

    def predict(
        self,
        current_features: Dict,
        recent_events:    List[Dict],
    ) -> Dict:
        """
        Generate an ensemble prediction.

        Args:
            current_features: Feature dict from FeatureBuilder for the latest event
            recent_events:    List of recent event dicts (for LSTM sequence)

        Returns:
            Combined prediction dict with source breakdown
        """
        results = {}

        # ── XGBoost prediction ─────────────────────────────────
        try:
            xgb_pred = self._get_xgb().predict(current_features)
            results["xgb"] = xgb_pred
            logger.debug(f"XGBoost: {xgb_pred['outcome']} ({xgb_pred['probability']:.2%})")
        except Exception as e:
            logger.warning(f"XGBoost prediction failed: {e}")
            results["xgb"] = None

        # ── LSTM prediction ────────────────────────────────────
        lstm_pred = None
        if len(recent_events) >= self.min_seq_events:
            try:
                lstm_pred = self._get_lstm().predict(recent_events)
                results["lstm"] = lstm_pred
                logger.debug(f"LSTM: {lstm_pred['outcome']} ({lstm_pred['probability']:.2%})")
            except Exception as e:
                logger.warning(f"LSTM prediction failed: {e}")
                results["lstm"] = None
        else:
            logger.info(f"LSTM skipped — need {self.min_seq_events} events, have {len(recent_events)}")
            results["lstm"] = None

        # ── Combine ────────────────────────────────────────────
        return self._combine(results)

    def _combine(self, results: Dict) -> Dict:
        xgb  = results.get("xgb")
        lstm = results.get("lstm")

        # Only one model available
        if xgb and not lstm:
            return {**xgb, "source": "xgb_only", "ensemble": False}
        if lstm and not xgb:
            return {**lstm, "source": "lstm_only", "ensemble": False}
        if not xgb and not lstm:
            return self._null_prediction()

        # Both available — weighted average of class probabilities
        xgb_cp  = xgb["class_probs"]
        lstm_cp = lstm["class_probs"]

        # Adjust weights by confidence
        xgb_conf  = xgb["confidence"]
        lstm_conf = lstm["confidence"]
        total_conf = xgb_conf * self.xgb_weight + lstm_conf * self.lstm_weight

        xgb_w  = (xgb_conf  * self.xgb_weight)  / total_conf if total_conf > 0 else self.xgb_weight
        lstm_w = (lstm_conf * self.lstm_weight) / total_conf if total_conf > 0 else self.lstm_weight

        labels = ["rejection", "neutral", "confirmation"]
        combined_probs = {}
        for label in labels:
            combined_probs[label] = round(
                xgb_cp.get(label, 0) * xgb_w + lstm_cp.get(label, 0) * lstm_w, 4
            )

        # Renormalize
        total = sum(combined_probs.values())
        if total > 0:
            combined_probs = {k: round(v / total, 4) for k, v in combined_probs.items()}

        best_label = max(combined_probs, key=combined_probs.get)
        best_prob  = combined_probs[best_label]

        # Agreement bonus: if both models agree, boost confidence
        agreement = xgb["outcome"] == lstm["outcome"]
        if agreement:
            best_prob = min(best_prob * 1.08, 0.97)  # 8% confidence boost

        # Direction probabilities
        direction_enc = xgb.get("class_probs", {})  # use ensemble class probs
        bull_prob = combined_probs.get("confirmation", 0.33)
        bear_prob = combined_probs.get("rejection",    0.33)

        return {
            "outcome":      best_label,
            "probability":  round(best_prob, 4),
            "confidence":   round((xgb_conf + lstm_conf) / 2, 4),
            "class_probs":  combined_probs,
            "bullish_prob": bull_prob,
            "bearish_prob": bear_prob,
            "source":       "ensemble",
            "ensemble":     True,
            "agreement":    agreement,
            "xgb_outcome":  xgb["outcome"],
            "lstm_outcome": lstm["outcome"],
            "xgb_weight":   round(xgb_w, 3),
            "lstm_weight":  round(lstm_w, 3),
        }

    def _null_prediction(self) -> Dict:
        return {
            "outcome": "neutral", "probability": 0.33, "confidence": 0.0,
            "class_probs": {"rejection": 0.33, "neutral": 0.34, "confirmation": 0.33},
            "bullish_prob": 0.33, "bearish_prob": 0.33,
            "source": "null", "ensemble": False,
        }

    def evaluate_agreement(self, recent_events: List[Dict], features: Dict) -> Dict:
        """
        Diagnostic tool: show what each model predicts individually
        before combining, useful for understanding disagreements.
        """
        pred = self.predict(features, recent_events)
        print(f"\n  Ensemble Breakdown:")
        print(f"  {'XGBoost':<12} → {pred.get('xgb_outcome','N/A')}")
        print(f"  {'LSTM':<12} → {pred.get('lstm_outcome','N/A')}")
        print(f"  {'Agreement':<12} → {'YES ✓' if pred.get('agreement') else 'NO — models disagree'}")
        print(f"  {'Final':<12} → {pred['outcome']} ({pred['probability']:.1%})")
        print(f"  {'Source':<12} → {pred['source']}")
        return pred
