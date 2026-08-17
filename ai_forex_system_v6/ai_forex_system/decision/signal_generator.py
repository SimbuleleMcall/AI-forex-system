"""
decision/signal_generator.py
Translates ML predictions into actionable trade signals with risk filtering.
"""

import logging
from typing import Dict, Optional

logger = logging.getLogger(__name__)


class SignalGenerator:
    def __init__(self, settings):
        self.min_probability = settings.MIN_PROBABILITY
        self.min_confidence  = settings.MIN_CONFIDENCE
        self.max_spread      = settings.MAX_SPREAD_PIPS

    def evaluate(self, prediction: Dict, market_context: Optional[Dict] = None) -> Dict:
        """
        Evaluate a prediction against risk rules.

        Returns a signal dict:
            {
                "action":     str,    # "BUY" / "SELL" / "NO_TRADE"
                "reason":     str,    # explanation
                "probability":float,
                "confidence": float,
                "risk_score": float,  # 0-1, higher = better
            }
        """
        prob       = prediction.get("probability",  0.0)
        confidence = prediction.get("confidence",   0.0)
        outcome    = prediction.get("outcome",      "neutral")
        bull_prob  = prediction.get("bullish_prob", 0.0)
        bear_prob  = prediction.get("bearish_prob", 0.0)

        # ── Gate 1: minimum probability ───────────────────────
        if prob < self.min_probability:
            return self._no_trade(f"Probability too low: {prob:.0%} < {self.min_probability:.0%}", prediction)

        # ── Gate 2: minimum confidence ─────────────────────────
        if confidence < self.min_confidence:
            return self._no_trade(f"Confidence too low: {confidence:.0%}", prediction)

        # ── Gate 3: neutral signal ─────────────────────────────
        if outcome == "neutral":
            return self._no_trade("Neutral outcome predicted", prediction)

        # ── Gate 4: spread (if market context provided) ────────
        if market_context:
            spread = market_context.get("spread_pips", 0.0)
            if spread > self.max_spread:
                return self._no_trade(f"Spread too wide: {spread} pips", prediction)

        # ── Risk score composite ───────────────────────────────
        risk_score = round((prob + confidence) / 2, 4)

        # ── Direction ──────────────────────────────────────────
        if bull_prob > bear_prob:
            action = "BUY"
            reason = f"Bullish confirmation — {bull_prob:.0%} probability"
        else:
            action = "SELL"
            reason = f"Bearish confirmation — {bear_prob:.0%} probability"

        logger.info(f"Signal: {action} | {reason} | Risk score: {risk_score:.2f}")

        return {
            "action":      action,
            "reason":      reason,
            "probability": prob,
            "confidence":  confidence,
            "risk_score":  risk_score,
            "class_probs": prediction.get("class_probs", {}),
        }

    def _no_trade(self, reason: str, prediction: Dict) -> Dict:
        return {
            "action":      "NO_TRADE",
            "reason":      reason,
            "probability": prediction.get("probability", 0.0),
            "confidence":  prediction.get("confidence",  0.0),
            "risk_score":  0.0,
            "class_probs": prediction.get("class_probs", {}),
        }


class RiskFilter:
    """Position sizing and risk management rules."""

    def __init__(self, settings):
        self.max_risk_pct  = 0.01   # 1% per trade
        self.max_positions = 3
        self.min_rr_ratio  = 1.5    # min reward:risk

    def calculate_lot_size(
        self,
        account_balance: float,
        stop_loss_pips: float,
        pip_value: float = 10.0,
    ) -> float:
        """Calculate lot size based on risk percentage."""
        if stop_loss_pips <= 0:
            return 0.01
        risk_amount   = account_balance * self.max_risk_pct
        lot_size      = risk_amount / (stop_loss_pips * pip_value)
        lot_size      = round(max(0.01, min(lot_size, 10.0)), 2)
        return lot_size

    def calculate_sl_tp(
        self,
        entry_price: float,
        direction: str,
        atr_pips: float,
        symbol: str = "EURUSD",
    ) -> Dict:
        """Calculate SL/TP based on ATR."""
        pip = 0.0001 if "JPY" not in symbol else 0.01
        sl_pips = atr_pips * 1.5
        tp_pips = sl_pips  * self.min_rr_ratio

        if direction == "BUY":
            sl = round(entry_price - sl_pips * pip, 5)
            tp = round(entry_price + tp_pips * pip, 5)
        else:
            sl = round(entry_price + sl_pips * pip, 5)
            tp = round(entry_price - tp_pips * pip, 5)

        return {"sl": sl, "tp": tp, "sl_pips": sl_pips, "tp_pips": tp_pips, "rr": self.min_rr_ratio}
