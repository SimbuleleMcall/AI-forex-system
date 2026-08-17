"""
market_data/candle_fetcher.py
Fetches OHLCV candle data from MT5 and stores to PostgreSQL.
Falls back to synthetic data when MT5 is unavailable (dev mode).
"""

import logging
import pandas as pd
import numpy as np
from datetime import datetime, timezone, timedelta
from typing import List, Dict, Optional
from database.db_connection import get_connection

logger = logging.getLogger(__name__)


class CandleFetcher:
    def __init__(self, connector):
        self.connector = connector

    def fetch(
        self,
        symbol: str,
        timeframe: str,
        count: int = 1000,
        from_date: Optional[datetime] = None,
    ) -> List[Dict]:
        """Fetch candles and store them. Returns list of candle dicts."""
        mt5 = self.connector.get_mt5()

        if mt5 and self.connector.is_connected:
            return self._fetch_from_mt5(mt5, symbol, timeframe, count, from_date)
        else:
            logger.info(f"MT5 unavailable — generating synthetic data for {symbol} {timeframe}")
            return self._generate_synthetic(symbol, timeframe, count)

    # ── MT5 path ──────────────────────────────────────────────
    def _fetch_from_mt5(self, mt5, symbol, timeframe, count, from_date):
        tf = self.connector.resolve_timeframe(timeframe)

        if from_date:
            rates = mt5.copy_rates_from(symbol, tf, from_date, count)
        else:
            rates = mt5.copy_rates_from_pos(symbol, tf, 0, count)

        if rates is None or len(rates) == 0:
            logger.warning(f"No rates returned for {symbol} {timeframe}")
            return []

        df = pd.DataFrame(rates)
        df["time"] = pd.to_datetime(df["time"], unit="s", utc=True)

        candles = df[["time", "open", "high", "low", "close", "tick_volume"]].rename(
            columns={"tick_volume": "volume"}
        ).to_dict("records")

        self._store(candles, symbol, timeframe)
        logger.info(f"Stored {len(candles)} candles for {symbol} {timeframe}")
        return candles

    # ── Synthetic fallback ────────────────────────────────────
    def _generate_synthetic(self, symbol, timeframe, count) -> List[Dict]:
        """Generate realistic random-walk candles for dev/testing."""
        tf_minutes = {"M1": 1, "M5": 5, "M15": 15, "H1": 60, "H4": 240, "D1": 1440}
        mins = tf_minutes.get(timeframe, 60)

        price_seeds = {"EURUSD": 1.0850, "GBPUSD": 1.2650, "USDJPY": 149.50,
                       "AUDUSD": 0.6550, "USDCAD": 1.3600}
        seed_price  = price_seeds.get(symbol, 1.1000)

        now = datetime.now(timezone.utc).replace(second=0, microsecond=0)
        candles = []
        price = seed_price

        for i in range(count, 0, -1):
            t = now - timedelta(minutes=mins * i)
            o = price
            change = np.random.normal(0, 0.0003)
            c = round(o + change, 5)
            h = round(max(o, c) + abs(np.random.normal(0, 0.0001)), 5)
            l = round(min(o, c) - abs(np.random.normal(0, 0.0001)), 5)
            v = int(np.random.uniform(500, 5000))
            candles.append({"time": t, "open": o, "high": h, "low": l, "close": c, "volume": v})
            price = c

        self._store(candles, symbol, timeframe)
        return candles

    # ── Storage ───────────────────────────────────────────────
    def _store(self, candles: List[Dict], symbol: str, timeframe: str):
        sql = """
        INSERT INTO candles (symbol, timeframe, time, open, high, low, close, volume)
        VALUES (%(symbol)s, %(timeframe)s, %(time)s, %(open)s, %(high)s, %(low)s, %(close)s, %(volume)s)
        ON CONFLICT (symbol, timeframe, time) DO NOTHING
        """
        rows = [{**c, "symbol": symbol, "timeframe": timeframe} for c in candles]
        with get_connection() as conn:
            with conn.cursor() as cur:
                cur.executemany(sql, rows)
