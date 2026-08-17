"""
mt5_setup/oanda_connector.py
Native Linux alternative to MT5 using OANDA's REST API.
No Wine required. Works on any OS.

Setup:
  1. Open free demo at: https://www.oanda.com/us-en/trading/accounts/open/demo/
  2. Get API token: My Account → Manage API Access
  3. Add to .env:
       OANDA_TOKEN=your_token_here
       OANDA_ACCOUNT_ID=your_account_id
       OANDA_ENV=practice   # or "live"
"""

import os
import logging
import requests
from datetime import datetime, timezone, timedelta
from typing import List, Dict, Optional

logger = logging.getLogger(__name__)

OANDA_URLS = {
    "practice": "https://api-fxpractice.oanda.com",
    "live":     "https://api-fxtrade.oanda.com",
}

# OANDA granularity → our timeframe strings
TF_MAP = {
    "M1":  "M1",
    "M5":  "M5",
    "M15": "M15",
    "H1":  "H1",
    "H4":  "H4",
    "D1":  "D",
}

# OANDA instrument format: EUR_USD not EURUSD
def _to_oanda(symbol: str) -> str:
    if "_" in symbol:
        return symbol
    return symbol[:3] + "_" + symbol[3:]


class OANDAConnector:
    """Drop-in replacement for MT5Connector using OANDA REST API."""

    def __init__(self, settings=None):
        self.token      = os.getenv("OANDA_TOKEN", "")
        self.account_id = os.getenv("OANDA_ACCOUNT_ID", "")
        self.env        = os.getenv("OANDA_ENV", "practice")
        self.base_url   = OANDA_URLS.get(self.env, OANDA_URLS["practice"])
        self._connected = False

        self.session = requests.Session()
        self.session.headers.update({
            "Authorization": f"Bearer {self.token}",
            "Content-Type":  "application/json",
        })

    def connect(self) -> bool:
        if not self.token:
            logger.error("OANDA_TOKEN not set in .env")
            return False
        try:
            resp = self.session.get(
                f"{self.base_url}/v3/accounts/{self.account_id}",
                timeout=10
            )
            resp.raise_for_status()
            data    = resp.json()
            account = data.get("account", {})
            balance = account.get("balance", "?")
            currency= account.get("currency", "?")
            logger.info(f"OANDA connected — balance: {balance} {currency} ({self.env})")
            self._connected = True
            return True
        except Exception as e:
            logger.error(f"OANDA connection failed: {e}")
            return False

    def disconnect(self):
        self._connected = False
        logger.info("OANDA disconnected")

    @property
    def is_connected(self) -> bool:
        return self._connected

    # ── Candle data ───────────────────────────────────────────
    def fetch_candles(
        self,
        symbol: str,
        timeframe: str,
        count: int = 500,
        from_date: Optional[datetime] = None,
    ) -> List[Dict]:
        instrument  = _to_oanda(symbol)
        granularity = TF_MAP.get(timeframe, "H1")
        url         = f"{self.base_url}/v3/instruments/{instrument}/candles"

        params = {
            "granularity": granularity,
            "count":       min(count, 5000),
            "price":       "M",  # midpoint
        }
        if from_date:
            params["from"] = from_date.strftime("%Y-%m-%dT%H:%M:%SZ")
            del params["count"]

        try:
            resp = self.session.get(url, params=params, timeout=15)
            resp.raise_for_status()
            candles_raw = resp.json().get("candles", [])
        except Exception as e:
            logger.error(f"OANDA candle fetch failed for {symbol}: {e}")
            return []

        candles = []
        for c in candles_raw:
            if not c.get("complete", True):
                continue
            mid = c.get("mid", {})
            candles.append({
                "time":   datetime.fromisoformat(c["time"].replace("Z", "+00:00")),
                "open":   float(mid.get("o", 0)),
                "high":   float(mid.get("h", 0)),
                "low":    float(mid.get("l", 0)),
                "close":  float(mid.get("c", 0)),
                "volume": int(c.get("volume", 0)),
            })

        logger.info(f"OANDA: {len(candles)} {timeframe} candles for {symbol}")
        return candles

    # ── Live price ────────────────────────────────────────────
    def get_price(self, symbol: str) -> Optional[Dict]:
        instrument = _to_oanda(symbol)
        url = f"{self.base_url}/v3/accounts/{self.account_id}/pricing"
        try:
            resp = self.session.get(url, params={"instruments": instrument}, timeout=5)
            resp.raise_for_status()
            prices = resp.json().get("prices", [])
            if not prices:
                return None
            p   = prices[0]
            bid = float(p["bids"][0]["price"])
            ask = float(p["asks"][0]["price"])
            return {"bid": bid, "ask": ask, "spread": round((ask - bid) * 10000, 1), "symbol": symbol}
        except Exception as e:
            logger.error(f"OANDA price fetch failed: {e}")
            return None

    # ── Place order ───────────────────────────────────────────
    def place_order(
        self,
        symbol: str,
        direction: str,   # "BUY" or "SELL"
        units: int,
        stop_loss: float,
        take_profit: float,
    ) -> Optional[Dict]:
        """
        Place a market order.
        units: positive = buy, negative = sell (OANDA convention)
        """
        instrument = _to_oanda(symbol)
        signed_units = units if direction == "BUY" else -units

        payload = {
            "order": {
                "type":         "MARKET",
                "instrument":   instrument,
                "units":        str(signed_units),
                "stopLossOnFill": {
                    "price": f"{stop_loss:.5f}",
                    "timeInForce": "GTC"
                },
                "takeProfitOnFill": {
                    "price": f"{take_profit:.5f}",
                    "timeInForce": "GTC"
                },
            }
        }

        url = f"{self.base_url}/v3/accounts/{self.account_id}/orders"
        try:
            resp = self.session.post(url, json=payload, timeout=10)
            resp.raise_for_status()
            data       = resp.json()
            trade_id   = data.get("orderFillTransaction", {}).get("tradeOpened", {}).get("tradeID")
            fill_price = data.get("orderFillTransaction", {}).get("price")
            logger.info(f"OANDA order filled: {direction} {symbol} @ {fill_price} (trade #{trade_id})")
            return {"trade_id": trade_id, "fill_price": fill_price, "status": "filled"}
        except Exception as e:
            logger.error(f"OANDA order failed: {e}")
            return None

    # ── Account info ──────────────────────────────────────────
    def get_account_summary(self) -> Optional[Dict]:
        url = f"{self.base_url}/v3/accounts/{self.account_id}/summary"
        try:
            resp = self.session.get(url, timeout=10)
            resp.raise_for_status()
            a = resp.json().get("account", {})
            return {
                "balance":       float(a.get("balance",      0)),
                "nav":           float(a.get("NAV",          0)),
                "unrealized_pl": float(a.get("unrealizedPL", 0)),
                "open_trades":   int(a.get("openTradeCount", 0)),
                "currency":      a.get("currency", "USD"),
            }
        except Exception as e:
            logger.error(f"Account summary failed: {e}")
            return None

    # ── Open trades ───────────────────────────────────────────
    def get_open_trades(self) -> List[Dict]:
        url = f"{self.base_url}/v3/accounts/{self.account_id}/openTrades"
        try:
            resp = self.session.get(url, timeout=10)
            resp.raise_for_status()
            trades = resp.json().get("trades", [])
            return [{
                "id":           t["id"],
                "instrument":   t["instrument"],
                "units":        int(t["currentUnits"]),
                "open_price":   float(t["price"]),
                "unrealized_pl":float(t.get("unrealizedPL", 0)),
                "open_time":    t["openTime"],
            } for t in trades]
        except Exception as e:
            logger.error(f"Open trades fetch failed: {e}")
            return []
