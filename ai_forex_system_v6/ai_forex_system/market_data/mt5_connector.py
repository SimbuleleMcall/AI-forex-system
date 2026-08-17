"""
market_data/mt5_connector.py
MetaTrader5 connection manager. Runs on Linux via Wine+MT5.
"""

import logging

logger = logging.getLogger(__name__)

try:
    import MetaTrader5 as mt5
    MT5_AVAILABLE = True
except ImportError:
    MT5_AVAILABLE = False
    logger.warning("MetaTrader5 package not installed — using mock mode")


class MT5Connector:
    def __init__(self, settings):
        self.login    = settings.MT5_LOGIN
        self.password = settings.MT5_PASSWORD
        self.server   = settings.MT5_SERVER
        self._connected = False

    def connect(self) -> bool:
        if not MT5_AVAILABLE:
            logger.warning("MT5 not available — running in mock mode")
            return False

        if not mt5.initialize():
            logger.error(f"MT5 initialize() failed: {mt5.last_error()}")
            return False

        if self.login:
            ok = mt5.login(self.login, password=self.password, server=self.server)
            if not ok:
                logger.error(f"MT5 login failed: {mt5.last_error()}")
                mt5.shutdown()
                return False

        self._connected = True
        info = mt5.account_info()
        logger.info(f"MT5 connected — account: {info.login if info else 'demo'}")
        return True

    def disconnect(self):
        if MT5_AVAILABLE and self._connected:
            mt5.shutdown()
            self._connected = False
            logger.info("MT5 disconnected")

    @property
    def is_connected(self) -> bool:
        return self._connected

    def get_mt5(self):
        """Return the raw mt5 module for use by fetchers."""
        if MT5_AVAILABLE:
            return mt5
        return None

    # ── Timeframe constants ────────────────────────────────────
    TIMEFRAME_MAP = {
        "M1":  1,
        "M5":  5,
        "M15": 15,
        "H1":  16385,
        "H4":  16388,
        "D1":  16408,
    }

    def resolve_timeframe(self, tf_str: str):
        """Convert string timeframe to MT5 constant."""
        if not MT5_AVAILABLE:
            return None
        mapping = {
            "M1":  mt5.TIMEFRAME_M1,
            "M5":  mt5.TIMEFRAME_M5,
            "M15": mt5.TIMEFRAME_M15,
            "H1":  mt5.TIMEFRAME_H1,
            "H4":  mt5.TIMEFRAME_H4,
            "D1":  mt5.TIMEFRAME_D1,
        }
        return mapping.get(tf_str, mt5.TIMEFRAME_H1)
