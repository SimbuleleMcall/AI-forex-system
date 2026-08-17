"""
correlation/aligner.py
Matches news events to the candle windows that follow them.
Core of the news → price reaction correlation engine.
"""

import logging
from datetime import timedelta
from typing import List, Dict, Optional
from database.db_connection import get_connection

logger = logging.getLogger(__name__)


class TimestampAligner:
    def __init__(self, settings):
        self.reaction_windows = settings.REACTION_WINDOWS  # minutes
        self.symbols          = settings.SYMBOLS

    def get_unanalyzed_events(self) -> List[Dict]:
        """Return news events not yet correlated."""
        sql = """
        SELECT ne.* FROM news_events ne
        WHERE ne.sentiment_score IS NOT NULL
          AND NOT EXISTS (
              SELECT 1 FROM correlations c WHERE c.news_id = ne.id
          )
        ORDER BY ne.timestamp DESC
        LIMIT 500
        """
        with get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql)
                return cur.fetchall()

    def get_candles_after_event(
        self, event: Dict, symbol: str = "EURUSD", timeframe: str = "M5"
    ) -> List[Dict]:
        """
        Fetch the candles that occurred within the largest reaction window
        after the news event timestamp.
        """
        max_window = max(self.reaction_windows)
        end_time   = event["timestamp"] + timedelta(minutes=max_window)

        sql = """
        SELECT * FROM candles
        WHERE symbol    = %(symbol)s
          AND timeframe = %(timeframe)s
          AND time      >= %(start_time)s
          AND time      <= %(end_time)s
        ORDER BY time ASC
        """
        with get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, {
                    "symbol":     symbol,
                    "timeframe":  timeframe,
                    "start_time": event["timestamp"],
                    "end_time":   end_time,
                })
                return cur.fetchall()

    def measure_pip_move(
        self, event_time, candles: List[Dict], window_minutes: int
    ) -> Dict:
        """
        Measure price movement in pips in the given window.
        Returns {'pip_move': float, 'direction': str}.
        """
        if not candles:
            return {"pip_move": 0.0, "direction": "none"}

        cutoff  = event_time + timedelta(minutes=window_minutes)
        window  = [c for c in candles if c["time"] <= cutoff]

        if not window:
            return {"pip_move": 0.0, "direction": "none"}

        open_price  = candles[0]["open"]
        close_price = window[-1]["close"]
        high        = max(c["high"]  for c in window)
        low         = min(c["low"]   for c in window)

        # Pip factor: 4-decimal pairs (EUR, GBP) vs 2-decimal (JPY)
        pip_factor  = 100 if open_price > 50 else 10_000
        net_move    = (close_price - open_price) * pip_factor
        total_range = (high - low) * pip_factor

        direction = "bullish" if net_move > 0 else "bearish" if net_move < 0 else "flat"

        return {
            "pip_move":   round(net_move,    2),
            "pip_range":  round(total_range, 2),
            "direction":  direction,
        }

    def store_correlation(
        self,
        event: Dict,
        sentiment: Dict,
        candles: List[Dict],
        patterns: Dict,
        symbol: str = "EURUSD",
        timeframe: str = "M5",
    ):
        """Persist correlation records for each reaction window."""
        sql = """
        INSERT INTO correlations
            (news_id, symbol, timeframe, reaction_window,
             pip_move, direction, candle_pattern, wick_ratio, body_ratio, outcome)
        VALUES
            (%(news_id)s, %(symbol)s, %(timeframe)s, %(reaction_window)s,
             %(pip_move)s, %(direction)s, %(candle_pattern)s,
             %(wick_ratio)s, %(body_ratio)s, %(outcome)s)
        """
        with get_connection() as conn:
            with conn.cursor() as cur:
                for window in self.reaction_windows:
                    move = self.measure_pip_move(event["timestamp"], candles, window)
                    # Determine outcome label
                    sentiment_dir = sentiment.get("direction", "Neutral").lower()
                    price_dir     = move["direction"]
                    if sentiment_dir == "bullish" and price_dir == "bullish":
                        outcome = "confirmation"
                    elif sentiment_dir == "bullish" and price_dir == "bearish":
                        outcome = "rejection"
                    elif sentiment_dir == "bearish" and price_dir == "bearish":
                        outcome = "confirmation"
                    elif sentiment_dir == "bearish" and price_dir == "bullish":
                        outcome = "rejection"
                    else:
                        outcome = "neutral"

                    cur.execute(sql, {
                        "news_id":        event["id"],
                        "symbol":         symbol,
                        "timeframe":      timeframe,
                        "reaction_window":window,
                        "pip_move":       move["pip_move"],
                        "direction":      move["direction"],
                        "candle_pattern": patterns.get("pattern", "unknown"),
                        "wick_ratio":     patterns.get("wick_ratio", 0.0),
                        "body_ratio":     patterns.get("body_ratio", 0.0),
                        "outcome":        outcome,
                    })
        logger.info(f"Stored correlations for event {event['id']}")
