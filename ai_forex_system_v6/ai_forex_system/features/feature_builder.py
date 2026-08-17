"""
features/feature_builder.py
Assembles ML-ready feature vectors from news + candle + correlation data.

ImpactScore = Sentiment × Surprise × Liquidity × Volatility × TrendAlignment
"""

import logging
import pandas as pd
import numpy as np
from typing import Dict, List, Optional
from database.db_connection import get_connection

logger = logging.getLogger(__name__)

# Session hours (UTC)
SESSIONS = {
    "Sydney":  (21, 6),
    "Tokyo":   (0,  9),
    "London":  (7,  16),
    "NewYork": (12, 21),
}


class FeatureBuilder:
    def __init__(self, settings):
        self.impact_weights   = settings.IMPACT_WEIGHTS
        self.category_weights = settings.CATEGORY_WEIGHTS

    def build_latest(self, limit: int = 100) -> Optional[Dict]:
        """Build features for the most recent unscored event."""
        sql = """
        SELECT ne.*, c.pip_move, c.direction, c.candle_pattern, c.wick_ratio, c.body_ratio
        FROM news_events ne
        JOIN correlations c ON c.news_id = ne.id
        WHERE c.reaction_window = 60
        ORDER BY ne.timestamp DESC
        LIMIT 1
        """
        with get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql)
                row = cur.fetchone()

        if not row:
            return None
        return self.build_from_row(dict(row))

    def build_dataset(self, min_events: int = 50) -> pd.DataFrame:
        """Build full feature matrix for model training."""
        sql = """
        SELECT ne.*, c.pip_move, c.direction, c.candle_pattern,
               c.wick_ratio, c.body_ratio, c.outcome, c.reaction_window
        FROM news_events ne
        JOIN correlations c ON c.news_id = ne.id
        WHERE ne.sentiment_score IS NOT NULL
        ORDER BY ne.timestamp DESC
        """
        with get_connection() as conn:
            df = pd.read_sql(sql, conn)

        if len(df) < min_events:
            logger.warning(f"Only {len(df)} events — need {min_events} for reliable training")

        return df.apply(lambda row: pd.Series(self.build_from_row(row.to_dict())), axis=1)

    def build_from_row(self, row: Dict) -> Dict:
        """Convert a DB row to a flat feature dict."""
        ts = row.get("timestamp")

        # ── Sentiment features ─────────────────────────────────
        sentiment_score = float(row.get("sentiment_score") or 0.0)
        sentiment_conf  = float(row.get("sentiment_conf")  or 0.5)
        direction_enc   = {"Bullish": 1, "Neutral": 0, "Bearish": -1}.get(
            row.get("sentiment_dir", "Neutral"), 0
        )

        # ── Impact features ────────────────────────────────────
        impact_weight   = self.impact_weights.get(row.get("impact", "Low"), 2)
        category_weight = self.category_weights.get(row.get("category", "Other"), 2)
        surprise        = _compute_surprise(row.get("actual"), row.get("forecast"))

        # ── Session features ───────────────────────────────────
        session_enc = 0
        if ts:
            hour = ts.hour if hasattr(ts, "hour") else 0
            session_enc = _encode_session(hour)

        # ── Candle / price features ────────────────────────────
        wick_ratio    = float(row.get("wick_ratio")    or 0.0)
        body_ratio    = float(row.get("body_ratio")    or 0.0)
        pattern_enc   = _encode_pattern(row.get("candle_pattern", "unknown"))

        # ── Composite ImpactScore ──────────────────────────────
        # Normalize to 0-1 range
        norm_impact   = impact_weight   / 10.0
        norm_category = category_weight / 10.0
        norm_surprise = min(abs(surprise), 5.0) / 5.0 if surprise else 0.5

        impact_score = round(
            abs(sentiment_score) * norm_surprise * norm_impact * norm_category, 4
        )

        # ── Target variable ────────────────────────────────────
        outcome_enc = {"confirmation": 1, "neutral": 0, "rejection": -1}.get(
            row.get("outcome", "neutral"), 0
        )

        return {
            # Sentiment
            "sentiment_score":  sentiment_score,
            "sentiment_conf":   sentiment_conf,
            "direction_enc":    direction_enc,
            # Impact
            "impact_weight":    impact_weight,
            "category_weight":  category_weight,
            "surprise":         surprise,
            # Session
            "session_enc":      session_enc,
            # Candle
            "wick_ratio":       wick_ratio,
            "body_ratio":       body_ratio,
            "pattern_enc":      pattern_enc,
            # Composite
            "impact_score":     impact_score,
            # Target
            "outcome":          outcome_enc,
        }


# ── Helpers ────────────────────────────────────────────────────

def _compute_surprise(actual: str, forecast: str) -> float:
    """Numeric deviation of actual from forecast."""
    try:
        a = float(str(actual).replace("%", "").replace("K", "000").replace("M", "000000"))
        f = float(str(forecast).replace("%", "").replace("K", "000").replace("M", "000000"))
        return round(a - f, 4)
    except Exception:
        return 0.0


def _encode_session(hour: int) -> int:
    """Encode trading session as integer."""
    if 7 <= hour < 12:   return 3  # London open — highest liquidity
    if 12 <= hour < 16:  return 4  # NY/London overlap — peak volatility
    if 16 <= hour < 21:  return 2  # NY session
    if 0 <= hour < 6:    return 1  # Tokyo
    return 0                        # Low liquidity


PATTERN_SCORES = {
    "momentum_bullish":        1.0,
    "bullish_engulfing":       0.9,
    "hammer_reversal":         0.7,
    "wick_rejection_lower":    0.6,
    "neutral_candle":          0.0,
    "doji":                   -0.1,
    "wick_rejection_upper":   -0.6,
    "shooting_star_rejection": -0.7,
    "bearish_engulfing":      -0.9,
    "momentum_bearish":       -1.0,
    "unknown":                 0.0,
}


def _encode_pattern(pattern: str) -> float:
    return PATTERN_SCORES.get(pattern, 0.0)
