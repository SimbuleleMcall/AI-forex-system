"""
lstm/regime_detector.py
Detects the current market regime so the system knows WHEN to trade.

Regimes:
  - TRENDING_BULL  → follow momentum, sentiment confirmation works best
  - TRENDING_BEAR  → follow momentum, sentiment confirmation works best
  - RANGING        → mean reversion, news often fades
  - HIGH_VOLATILITY→ widen SL, reduce size, wait for confirmation
  - LOW_LIQUIDITY  → avoid trading (Asia session dead zones, holidays)
  - PANIC          → avoid or go contrarian only

This is Phase 7 from the project plan.
The same strategy that returns +20% in a trending market
can lose -15% in a ranging market if you don't adjust.
"""

import logging
import numpy as np
import pandas as pd
from datetime import datetime, timezone
from typing import Dict, List, Optional

logger = logging.getLogger(__name__)


class RegimeDetector:

    REGIMES = [
        "TRENDING_BULL",
        "TRENDING_BEAR",
        "RANGING",
        "HIGH_VOLATILITY",
        "LOW_LIQUIDITY",
        "PANIC",
        "UNKNOWN",
    ]

    # How each regime affects the trading strategy
    REGIME_PARAMS = {
        "TRENDING_BULL":   {"trade": True,  "sl_mult": 1.2, "size_mult": 1.0, "min_prob": 0.60},
        "TRENDING_BEAR":   {"trade": True,  "sl_mult": 1.2, "size_mult": 1.0, "min_prob": 0.60},
        "RANGING":         {"trade": True,  "sl_mult": 1.0, "size_mult": 0.7, "min_prob": 0.72},
        "HIGH_VOLATILITY": {"trade": True,  "sl_mult": 2.0, "size_mult": 0.5, "min_prob": 0.75},
        "LOW_LIQUIDITY":   {"trade": False, "sl_mult": 1.5, "size_mult": 0.3, "min_prob": 0.85},
        "PANIC":           {"trade": False, "sl_mult": 2.5, "size_mult": 0.2, "min_prob": 0.90},
        "UNKNOWN":         {"trade": True,  "sl_mult": 1.5, "size_mult": 0.7, "min_prob": 0.70},
    }

    def __init__(self, settings=None):
        self.settings       = settings
        self.atr_period     = 14
        self.adx_period     = 14
        self.bb_period      = 20
        self.bb_std         = 2.0
        self.panic_atr_mult = 3.0   # ATR > 3x average = panic

    def detect(self, candles: pd.DataFrame, session: Optional[str] = None) -> Dict:
        """
        Analyze recent candles and return regime information.

        Returns:
            {
                "regime":       str,    # e.g. "TRENDING_BULL"
                "confidence":   float,  # 0-1
                "trade":        bool,   # should we trade?
                "sl_mult":      float,  # stop-loss multiplier
                "size_mult":    float,  # position size multiplier
                "min_prob":     float,  # minimum signal probability required
                "details":      dict,   # raw indicator values
            }
        """
        if candles is None or len(candles) < self.atr_period + 5:
            return self._regime_result("UNKNOWN", 0.3, {})

        df = candles.copy()
        df = df.sort_values("time").reset_index(drop=True)

        # ── Compute indicators ─────────────────────────────────
        details = {}

        # ATR
        atr = self._atr(df)
        atr_ma = atr.rolling(50).mean()
        details["atr_current"] = round(float(atr.iloc[-1]) * 10_000, 1)
        details["atr_avg"]     = round(float(atr_ma.iloc[-1]) * 10_000, 1) if not atr_ma.isnull().iloc[-1] else 0

        # ADX (trend strength)
        adx = self._adx(df)
        details["adx"] = round(float(adx.iloc[-1]), 1) if adx is not None else 0

        # Bollinger Band width (volatility proxy)
        close    = df["close"]
        bb_mid   = close.rolling(self.bb_period).mean()
        bb_std   = close.rolling(self.bb_period).std()
        bb_width = ((bb_std * 2 * 2) / bb_mid * 100).iloc[-1]
        details["bb_width"] = round(float(bb_width), 2) if not np.isnan(bb_width) else 0

        # Price vs moving averages
        ma20 = close.rolling(20).mean().iloc[-1]
        ma50 = close.rolling(50).mean().iloc[-1]
        price = float(close.iloc[-1])
        details["above_ma20"] = price > float(ma20) if not np.isnan(ma20) else None
        details["above_ma50"] = price > float(ma50) if not np.isnan(ma50) else None

        # Recent momentum (last 10 candles net direction)
        recent = df.tail(10)
        bullish_candles = (recent["close"] > recent["open"]).sum()
        details["momentum_score"] = int(bullish_candles)  # 0-10

        # Session
        if session:
            details["session"] = session
        else:
            hour = datetime.now(timezone.utc).hour
            details["session"] = self._current_session(hour)

        # ── Classify regime ────────────────────────────────────
        regime, confidence = self._classify(details, atr, atr_ma)
        return self._regime_result(regime, confidence, details)

    def _classify(self, d: Dict, atr: pd.Series, atr_ma: pd.Series) -> tuple:
        adx       = d.get("adx", 0)
        bb_width  = d.get("bb_width", 0)
        mom       = d.get("momentum_score", 5)
        session   = d.get("session", "Unknown")
        atr_curr  = d.get("atr_current", 0)
        atr_avg   = d.get("atr_avg", atr_curr)
        above_ma20 = d.get("above_ma20", True)
        above_ma50 = d.get("above_ma50", True)

        # ── PANIC: extreme volatility spike ───────────────────
        if atr_avg > 0 and atr_curr > atr_avg * self.panic_atr_mult:
            return "PANIC", 0.85

        # ── LOW LIQUIDITY: dead sessions ──────────────────────
        if session in ("Dead", "Asia_quiet"):
            return "LOW_LIQUIDITY", 0.75

        # ── HIGH VOLATILITY: elevated but not panic ────────────
        if atr_avg > 0 and atr_curr > atr_avg * 1.8:
            return "HIGH_VOLATILITY", 0.70

        # ── TRENDING: ADX > 25 = strong trend ─────────────────
        if adx > 25:
            if above_ma20 and above_ma50 and mom >= 6:
                return "TRENDING_BULL", min(0.5 + (adx - 25) / 50, 0.92)
            elif not above_ma20 and not above_ma50 and mom <= 4:
                return "TRENDING_BEAR", min(0.5 + (adx - 25) / 50, 0.92)

        # ── RANGING: ADX < 20, tight BB ───────────────────────
        if adx < 20 and bb_width < 0.5:
            return "RANGING", 0.65

        return "UNKNOWN", 0.4

    def _regime_result(self, regime: str, confidence: float, details: Dict) -> Dict:
        params = self.REGIME_PARAMS.get(regime, self.REGIME_PARAMS["UNKNOWN"])
        return {
            "regime":     regime,
            "confidence": round(confidence, 3),
            "details":    details,
            **params,
        }

    # ── Indicator calculations ────────────────────────────────

    def _atr(self, df: pd.DataFrame) -> pd.Series:
        high, low, close = df["high"], df["low"], df["close"]
        tr = pd.concat([
            high - low,
            (high - close.shift()).abs(),
            (low  - close.shift()).abs(),
        ], axis=1).max(axis=1)
        return tr.rolling(self.atr_period).mean()

    def _adx(self, df: pd.DataFrame) -> Optional[pd.Series]:
        try:
            high, low, close = df["high"], df["low"], df["close"]
            up   = high.diff()
            down = -low.diff()
            plus_dm  = up.where((up > down) & (up > 0),   0.0)
            minus_dm = down.where((down > up) & (down > 0), 0.0)
            atr  = self._atr(df)
            plus_di  = 100 * plus_dm.rolling(self.adx_period).mean()  / atr
            minus_di = 100 * minus_dm.rolling(self.adx_period).mean() / atr
            dx = (100 * (plus_di - minus_di).abs() / (plus_di + minus_di + 1e-9))
            return dx.rolling(self.adx_period).mean()
        except Exception:
            return None

    def _current_session(self, hour: int) -> str:
        if 7  <= hour < 12: return "London"
        if 12 <= hour < 17: return "NY_London_overlap"
        if 17 <= hour < 21: return "NewYork"
        if 0  <= hour < 3:  return "Tokyo"
        if 21 <= hour or hour < 0: return "Dead"
        return "Asia_quiet"

    def summary(self, regime_dict: Dict) -> str:
        r = regime_dict["regime"]
        c = regime_dict["confidence"]
        t = "✓ TRADE" if regime_dict["trade"] else "✗ NO TRADE"
        return (f"Regime: {r} ({c:.0%} confidence) | {t} | "
                f"SL×{regime_dict['sl_mult']} | Size×{regime_dict['size_mult']} | "
                f"MinProb={regime_dict['min_prob']:.0%}")
