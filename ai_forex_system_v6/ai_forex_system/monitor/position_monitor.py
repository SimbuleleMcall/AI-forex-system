"""
monitor/position_monitor.py
Watches all open trades every N seconds and manages them automatically.

Per trade it:
  1. Updates live P&L from current price
  2. Moves SL to breakeven after threshold profit
  3. Trails the stop as price moves in favour
  4. Partially closes at configurable profit target
  5. Force-closes stale trades after max duration
  6. Tracks circuit breaker — pauses trading after drawdown

Run standalone:
  python -m monitor.run_monitor
"""

import logging
import time
from datetime import datetime, timezone, timedelta
from typing import Dict, List, Optional
from dataclasses import dataclass, field

logger = logging.getLogger(__name__)


# ─────────────────────────────────────────────────────────────
# Config
# ─────────────────────────────────────────────────────────────

@dataclass
class MonitorConfig:
    breakeven_trigger_pips:  float = 15.0
    breakeven_buffer_pips:   float = 1.0
    trail_trigger_pips:      float = 20.0
    trail_distance_pips:     float = 12.0
    partial_close_pips:      float = 30.0
    partial_close_pct:       float = 0.50
    max_daily_loss_pips:     float = 80.0
    max_consecutive_losses:  int   = 4
    pause_duration_minutes:  int   = 120
    poll_interval_seconds:   int   = 30
    max_trade_duration_hours:float = 24.0


# ─────────────────────────────────────────────────────────────
# Managed trade state
# ─────────────────────────────────────────────────────────────

@dataclass
class ManagedTrade:
    db_id:           int
    symbol:          str
    direction:       str
    entry_price:     float
    current_sl:      float
    current_tp:      float
    lot_size:        float
    open_time:       datetime
    mt5_ticket:      Optional[int] = None
    breakeven_set:   bool  = False
    trailing_active: bool  = False
    partial_closed:  bool  = False
    current_price:   float = 0.0
    current_pnl_pips:float = 0.0
    peak_pnl_pips:   float = 0.0


# ─────────────────────────────────────────────────────────────
# Monitor
# ─────────────────────────────────────────────────────────────

class PositionMonitor:

    def __init__(self, connector, settings, config: Optional[MonitorConfig] = None):
        self.connector  = connector
        self.settings   = settings
        self.config     = config or MonitorConfig()
        self.trades:    Dict[int, ManagedTrade] = {}
        self.running    = False

        self.daily_loss_pips    = 0.0
        self.consecutive_losses = 0
        self.trading_paused     = False
        self.pause_until:       Optional[datetime] = None
        self.last_reset_date:   Optional[object]   = None

        # Paper-mode price simulation
        self._paper_prices = {
            "EURUSD": 1.0850, "GBPUSD": 1.2650,
            "USDJPY": 149.50, "AUDUSD": 0.6550, "USDCAD": 1.3600,
        }

    # ─── Main loop ────────────────────────────────────────────

    def start(self):
        self.running = True
        logger.info(f"Position monitor started — poll every {self.config.poll_interval_seconds}s")
        while self.running:
            try:
                self._tick()
            except Exception as e:
                logger.error(f"Monitor tick error: {e}", exc_info=True)
            time.sleep(self.config.poll_interval_seconds)

    def stop(self):
        self.running = False
        logger.info("Position monitor stopped")

    # ─── Single tick ─────────────────────────────────────────

    def _tick(self):
        now = datetime.now(timezone.utc)

        # Midnight reset
        if self.last_reset_date != now.date():
            self.daily_loss_pips    = 0.0
            self.consecutive_losses = 0
            self.last_reset_date    = now.date()
            logger.info("Daily stats reset")

        # Unfreeze if pause expired
        if self.trading_paused and self.pause_until and now >= self.pause_until:
            self.trading_paused = False
            self.pause_until    = None
            logger.info("Trading pause expired — resuming")

        self._sync_open_trades()

        if not self.trades:
            logger.debug("No open trades to monitor")
            return

        for db_id in list(self.trades.keys()):
            trade = self.trades[db_id]
            price = self._get_price(trade.symbol)
            if price is None:
                continue

            trade.current_price = price
            trade = self._update_pnl(trade)
            trade = self._check_breakeven(trade)
            trade = self._check_trailing(trade)
            trade = self._check_partial(trade)
            trade = self._check_force_close(trade, now)

            if db_id in self.trades:   # may have been removed by force close
                self.trades[db_id] = trade

            logger.info(
                f"[{trade.symbol}] {trade.direction} | "
                f"price={price:.5f} | pnl={trade.current_pnl_pips:+.1f}p | "
                f"sl={trade.current_sl:.5f} "
                f"{'[BE]' if trade.breakeven_set else ''}"
                f"{'[TRAIL]' if trade.trailing_active else ''}"
                f"{'[PARTIAL]' if trade.partial_closed else ''}"
            )

    # ─── P&L ─────────────────────────────────────────────────

    def _update_pnl(self, t: ManagedTrade) -> ManagedTrade:
        pip = _pip(t.symbol)
        t.current_pnl_pips = (
            (t.current_price - t.entry_price) / pip if t.direction == "BUY"
            else (t.entry_price - t.current_price) / pip
        )
        if t.current_pnl_pips > t.peak_pnl_pips:
            t.peak_pnl_pips = t.current_pnl_pips
        return t

    # ─── Breakeven ────────────────────────────────────────────

    def _check_breakeven(self, t: ManagedTrade) -> ManagedTrade:
        if t.breakeven_set or t.current_pnl_pips < self.config.breakeven_trigger_pips:
            return t
        pip    = _pip(t.symbol)
        buf    = self.config.breakeven_buffer_pips * pip
        new_sl = t.entry_price + buf if t.direction == "BUY" else t.entry_price - buf
        if (t.direction == "BUY"  and new_sl > t.current_sl) or \
           (t.direction == "SELL" and new_sl < t.current_sl):
            self._send_sl(t, new_sl)
            t.current_sl    = new_sl
            t.breakeven_set = True
            logger.info(f"[{t.symbol}] ✓ Breakeven set → {new_sl:.5f}")
        return t

    # ─── Trailing stop ────────────────────────────────────────

    def _check_trailing(self, t: ManagedTrade) -> ManagedTrade:
        if t.current_pnl_pips < self.config.trail_trigger_pips:
            return t
        t.trailing_active = True
        pip  = _pip(t.symbol)
        dist = self.config.trail_distance_pips * pip
        if t.direction == "BUY":
            ideal = t.current_price - dist
            if ideal > t.current_sl:
                self._send_sl(t, ideal)
                t.current_sl = ideal
                logger.info(f"[{t.symbol}] ↑ Trail → SL={ideal:.5f}")
        else:
            ideal = t.current_price + dist
            if ideal < t.current_sl:
                self._send_sl(t, ideal)
                t.current_sl = ideal
                logger.info(f"[{t.symbol}] ↓ Trail → SL={ideal:.5f}")
        return t

    # ─── Partial close ────────────────────────────────────────

    def _check_partial(self, t: ManagedTrade) -> ManagedTrade:
        if t.partial_closed or t.current_pnl_pips < self.config.partial_close_pips:
            return t
        lots = round(t.lot_size * self.config.partial_close_pct, 2)
        if lots >= 0.01 and self._send_partial_close(t, lots):
            t.partial_closed = True
            t.lot_size       = round(t.lot_size - lots, 2)
            logger.info(f"[{t.symbol}] ½ Partial close {lots}L @ {t.current_pnl_pips:.1f}p")
        return t

    # ─── Force close ─────────────────────────────────────────

    def _check_force_close(self, t: ManagedTrade, now: datetime) -> ManagedTrade:
        age_h = (now - t.open_time).total_seconds() / 3600
        if age_h >= self.config.max_trade_duration_hours:
            logger.warning(f"[{t.symbol}] Force close — open {age_h:.1f}h")
            self._close_trade(t, "max_duration")
        return t

    # ─── Circuit breaker ─────────────────────────────────────

    def record_close(self, pnl_pips: float):
        if pnl_pips < 0:
            self.daily_loss_pips    += abs(pnl_pips)
            self.consecutive_losses += 1
        else:
            self.consecutive_losses = 0

        if self.daily_loss_pips >= self.config.max_daily_loss_pips:
            self._pause(f"daily loss {self.daily_loss_pips:.0f}p")
        elif self.consecutive_losses >= self.config.max_consecutive_losses:
            self._pause(f"{self.consecutive_losses} consecutive losses")

    def _pause(self, reason: str):
        self.trading_paused = True
        self.pause_until    = datetime.now(timezone.utc) + timedelta(
            minutes=self.config.pause_duration_minutes)
        logger.warning(f"⛔ TRADING PAUSED ({reason}) until {self.pause_until.strftime('%H:%M UTC')}")

    def is_trading_allowed(self) -> bool:
        if self.trading_paused:
            mins = int((self.pause_until - datetime.now(timezone.utc)).total_seconds() / 60) \
                   if self.pause_until else 0
            logger.info(f"Trading paused ({mins}m remaining)")
            return False
        return True

    # ─── Broker calls ─────────────────────────────────────────

    def _send_sl(self, t: ManagedTrade, new_sl: float):
        mt5 = self._mt5()
        if mt5 and t.mt5_ticket:
            r = mt5.order_send({
                "action":   mt5.TRADE_ACTION_SLTP,
                "position": t.mt5_ticket,
                "sl": new_sl, "tp": t.current_tp,
            })
            if r.retcode != mt5.TRADE_RETCODE_DONE:
                logger.error(f"SL modify failed: {r.retcode} {r.comment}")
                return
        self._db_update_sl(t.db_id, new_sl)

    def _send_partial_close(self, t: ManagedTrade, lots: float) -> bool:
        mt5 = self._mt5()
        if mt5 and t.mt5_ticket:
            typ = mt5.ORDER_TYPE_SELL if t.direction == "BUY" else mt5.ORDER_TYPE_BUY
            r = mt5.order_send({
                "action": mt5.TRADE_ACTION_DEAL, "position": t.mt5_ticket,
                "symbol": t.symbol, "volume": lots, "type": typ,
                "price": t.current_price, "deviation": 10,
                "magic": 20260509, "comment": "partial",
                "type_filling": mt5.ORDER_FILLING_IOC,
            })
            if r.retcode != mt5.TRADE_RETCODE_DONE:
                logger.error(f"Partial close failed: {r.retcode}")
                return False
        return True

    def _close_trade(self, t: ManagedTrade, reason: str = "manual"):
        mt5 = self._mt5()
        if mt5 and t.mt5_ticket:
            typ = mt5.ORDER_TYPE_SELL if t.direction == "BUY" else mt5.ORDER_TYPE_BUY
            mt5.order_send({
                "action": mt5.TRADE_ACTION_DEAL, "position": t.mt5_ticket,
                "symbol": t.symbol, "volume": t.lot_size, "type": typ,
                "price": t.current_price, "deviation": 20,
                "magic": 20260509, "comment": reason,
                "type_filling": mt5.ORDER_FILLING_IOC,
            })
        self._db_close(t.db_id, t.current_price, t.current_pnl_pips)
        self.record_close(t.current_pnl_pips)
        self.trades.pop(t.db_id, None)

    # ─── Price feed ───────────────────────────────────────────

    def _get_price(self, symbol: str) -> Optional[float]:
        mt5 = self._mt5()
        if mt5:
            tick = mt5.symbol_info_tick(symbol)
            if tick:
                return (tick.bid + tick.ask) / 2.0
        # Paper simulation
        import random
        p = self._paper_prices.get(symbol, 1.1)
        p *= (1 + random.gauss(0, 0.00015))
        self._paper_prices[symbol] = p
        return p

    def _mt5(self):
        mt5 = self.connector.get_mt5() if hasattr(self.connector, "get_mt5") else None
        return mt5 if (mt5 and self.connector.is_connected) else None

    # ─── DB ───────────────────────────────────────────────────

    def _sync_open_trades(self):
        try:
            from database.db_connection import get_connection
            with get_connection() as conn:
                with conn.cursor() as cur:
                    cur.execute("""
                        SELECT id,symbol,direction,entry_price,
                               stop_loss,take_profit,lot_size,open_time
                        FROM trades WHERE status='open'
                    """)
                    for row in cur.fetchall():
                        if row["id"] not in self.trades:
                            self.trades[row["id"]] = ManagedTrade(
                                db_id=row["id"], symbol=row["symbol"],
                                direction=row["direction"], entry_price=row["entry_price"],
                                current_sl=row["stop_loss"], current_tp=row["take_profit"],
                                lot_size=row["lot_size"], open_time=row["open_time"],
                            )
                            logger.info(f"Now tracking trade #{row['id']} {row['symbol']}")
        except Exception as e:
            logger.error(f"Sync failed: {e}")

    def _db_update_sl(self, trade_id: int, sl: float):
        try:
            from database.db_connection import get_connection
            with get_connection() as conn:
                with conn.cursor() as cur:
                    cur.execute("UPDATE trades SET stop_loss=%s WHERE id=%s", (sl, trade_id))
        except Exception as e:
            logger.error(f"DB SL update: {e}")

    def _db_close(self, trade_id: int, price: float, pnl: float):
        try:
            from database.db_connection import get_connection
            with get_connection() as conn:
                with conn.cursor() as cur:
                    cur.execute("""
                        UPDATE trades
                        SET status='closed', close_price=%s, pnl_pips=%s, close_time=%s
                        WHERE id=%s
                    """, (price, pnl, datetime.now(timezone.utc), trade_id))
        except Exception as e:
            logger.error(f"DB trade close: {e}")

    # ─── Summary ─────────────────────────────────────────────

    def get_status(self) -> dict:
        return {
            "open_trades":        len(self.trades),
            "trading_paused":     self.trading_paused,
            "pause_until":        self.pause_until.isoformat() if self.pause_until else None,
            "daily_loss_pips":    round(self.daily_loss_pips, 1),
            "consecutive_losses": self.consecutive_losses,
            "trades": [{
                "id":        t.db_id,
                "symbol":    t.symbol,
                "direction": t.direction,
                "pnl_pips":  round(t.current_pnl_pips, 1),
                "breakeven": t.breakeven_set,
                "trailing":  t.trailing_active,
                "partial":   t.partial_closed,
            } for t in self.trades.values()],
        }


def _pip(symbol: str) -> float:
    return 0.01 if "JPY" in symbol else 0.0001
