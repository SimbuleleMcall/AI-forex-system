"""
correlation/candle_patterns.py
Detects key candlestick patterns relevant to news reactions.
"""

import logging
from typing import List, Dict

logger = logging.getLogger(__name__)


class CandlePatternDetector:
    """
    Detects single and multi-candle patterns from OHLCV data.
    Focuses on patterns most relevant to post-news price action:
    - Engulfing (bullish / bearish)
    - Pin bar / Hammer / Shooting star
    - Doji
    - Momentum candle
    - Wick rejection
    """

    def detect(self, candles: List[Dict]) -> Dict:
        """
        Analyze the first 1-3 candles after a news event.
        Returns a dict with pattern label, wick_ratio, body_ratio, etc.
        """
        if not candles:
            return self._empty()

        c1 = candles[0]
        result = self._analyze_single(c1)

        # Two-candle patterns
        if len(candles) >= 2:
            c2 = candles[1]
            engulf = self._check_engulfing(c1, c2)
            if engulf:
                result["pattern"] = engulf

        return result

    # ── Single-candle analysis ────────────────────────────────
    def _analyze_single(self, c: Dict) -> Dict:
        o, h, l, cl = c["open"], c["high"], c["low"], c["close"]
        body     = abs(cl - o)
        full_range = h - l

        if full_range == 0:
            return self._empty()

        body_ratio = round(body / full_range, 4)
        upper_wick = h - max(o, cl)
        lower_wick = min(o, cl) - l
        wick_ratio = round((upper_wick + lower_wick) / full_range, 4) if full_range else 0.0

        bullish = cl > o

        # Pattern classification
        if body_ratio < 0.1:
            pattern = "doji"
        elif body_ratio > 0.75:
            pattern = "momentum_bullish" if bullish else "momentum_bearish"
        elif upper_wick > body * 2 and lower_wick < body * 0.5:
            pattern = "shooting_star_rejection"
        elif lower_wick > body * 2 and upper_wick < body * 0.5:
            pattern = "hammer_reversal"
        elif upper_wick > body * 1.5:
            pattern = "wick_rejection_upper"
        elif lower_wick > body * 1.5:
            pattern = "wick_rejection_lower"
        else:
            pattern = "neutral_candle"

        return {
            "pattern":    pattern,
            "body_ratio": body_ratio,
            "wick_ratio": wick_ratio,
            "bullish":    bullish,
            "body_pips":  round(body * 10_000, 1),
            "range_pips": round(full_range * 10_000, 1),
        }

    # ── Two-candle patterns ───────────────────────────────────
    def _check_engulfing(self, c1: Dict, c2: Dict) -> str:
        """Check if c2 engulfs c1."""
        body1 = abs(c1["close"] - c1["open"])
        body2 = abs(c2["close"] - c2["open"])

        if body2 < body1 * 1.0:  # c2 must be at least as large
            return ""

        c1_bullish = c1["close"] > c1["open"]
        c2_bullish = c2["close"] > c2["open"]

        # Bullish engulfing: c1 bearish, c2 bullish, c2 body wraps c1
        if not c1_bullish and c2_bullish:
            if c2["open"] <= c1["close"] and c2["close"] >= c1["open"]:
                return "bullish_engulfing"

        # Bearish engulfing: c1 bullish, c2 bearish, c2 body wraps c1
        if c1_bullish and not c2_bullish:
            if c2["open"] >= c1["close"] and c2["close"] <= c1["open"]:
                return "bearish_engulfing"

        return ""

    # ── Pattern interpretation ────────────────────────────────
    PATTERN_BIAS = {
        "momentum_bullish":       ("bullish",   0.8),
        "momentum_bearish":       ("bearish",   0.8),
        "bullish_engulfing":      ("bullish",   0.75),
        "bearish_engulfing":      ("bearish",   0.75),
        "hammer_reversal":        ("bullish",   0.65),
        "shooting_star_rejection":("bearish",   0.65),
        "wick_rejection_upper":   ("bearish",   0.55),
        "wick_rejection_lower":   ("bullish",   0.55),
        "doji":                   ("neutral",   0.4),
        "neutral_candle":         ("neutral",   0.3),
    }

    def get_bias(self, pattern: str):
        """Return (direction, strength) tuple for a pattern."""
        return self.PATTERN_BIAS.get(pattern, ("neutral", 0.3))

    def _empty(self) -> Dict:
        return {
            "pattern":    "unknown",
            "body_ratio": 0.0,
            "wick_ratio": 0.0,
            "bullish":    False,
            "body_pips":  0.0,
            "range_pips": 0.0,
        }
