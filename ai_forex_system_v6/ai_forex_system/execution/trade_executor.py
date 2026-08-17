"""
execution/trade_executor.py
Places trades via MT5 and logs them to the database.
Runs in paper-trade mode by default until LIVE_TRADING=true is set.
"""

import logging
import os
from datetime import datetime, timezone
from typing import Dict, Optional
from database.db_connection import get_connection

logger = logging.getLogger(__name__)

LIVE_TRADING = os.getenv("LIVE_TRADING", "false").lower() == "true"


class TradeExecutor:
    def __init__(self, connector):
        self.connector   = connector
        self.live_trading = LIVE_TRADING
        if self.live_trading:
            logger.warning("⚠️  LIVE TRADING MODE ACTIVE")
        else:
            logger.info("Paper trading mode (set LIVE_TRADING=true to go live)")

    def execute(self, signal: Dict, risk_params: Dict) -> Optional[Dict]:
        """
        Execute a trade signal.

        Args:
            signal:      Output from SignalGenerator.evaluate()
            risk_params: Output from RiskFilter.calculate_sl_tp() + lot_size

        Returns:
            Trade record dict or None on failure.
        """
        if signal["action"] == "NO_TRADE":
            logger.info(f"No trade: {signal['reason']}")
            return None

        trade = {
            "symbol":      risk_params["symbol"],
            "direction":   signal["action"],
            "lot_size":    risk_params["lot_size"],
            "entry_price": risk_params["entry_price"],
            "stop_loss":   risk_params["sl"],
            "take_profit": risk_params["tp"],
            "open_time":   datetime.now(timezone.utc),
            "status":      "open",
        }

        if self.live_trading and self.connector.is_connected:
            result = self._send_mt5_order(trade)
            if not result:
                return None
            trade["mt5_ticket"] = result.get("ticket")
        else:
            logger.info(f"[PAPER] {trade['direction']} {trade['symbol']} "
                        f"@ {trade['entry_price']} SL:{trade['stop_loss']} TP:{trade['take_profit']}")

        self._store_trade(trade)
        return trade

    def _send_mt5_order(self, trade: Dict) -> Optional[Dict]:
        mt5 = self.connector.get_mt5()
        if not mt5:
            return None

        order_type = mt5.ORDER_TYPE_BUY if trade["direction"] == "BUY" else mt5.ORDER_TYPE_SELL

        request = {
            "action":       mt5.TRADE_ACTION_DEAL,
            "symbol":       trade["symbol"],
            "volume":       trade["lot_size"],
            "type":         order_type,
            "price":        trade["entry_price"],
            "sl":           trade["stop_loss"],
            "tp":           trade["take_profit"],
            "deviation":    10,
            "magic":        20260509,
            "comment":      "ai_forex_sentiment",
            "type_time":    mt5.ORDER_TIME_GTC,
            "type_filling": mt5.ORDER_FILLING_IOC,
        }

        result = mt5.order_send(request)
        if result.retcode != mt5.TRADE_RETCODE_DONE:
            logger.error(f"MT5 order failed: {result.retcode} — {result.comment}")
            return None

        logger.info(f"MT5 order placed: ticket #{result.order}")
        return {"ticket": result.order}

    def _store_trade(self, trade: Dict):
        sql = """
        INSERT INTO trades
            (symbol, direction, lot_size, entry_price, stop_loss, take_profit, open_time, status)
        VALUES
            (%(symbol)s, %(direction)s, %(lot_size)s, %(entry_price)s,
             %(stop_loss)s, %(take_profit)s, %(open_time)s, %(status)s)
        RETURNING id
        """
        with get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, trade)
                row = cur.fetchone()
                trade["id"] = row["id"] if row else None
        logger.info(f"Trade stored: id={trade.get('id')}")
