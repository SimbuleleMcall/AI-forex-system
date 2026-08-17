"""
backtesting/engine_slippage.py
Full backtest engine with realistic slippage, spread, commission, and swap.

This replaces engine.py for serious backtesting.
The basic engine.py showed theoretical results.
This engine shows REALISTIC results — what you would actually make.
"""

import logging
import pandas as pd
import numpy as np
from datetime import datetime, timezone, timedelta
from typing import List, Dict, Optional
from dataclasses import dataclass, field

from backtesting.slippage import SlippageSimulator, BrokerProfile, BROKER_PROFILES
from backtesting.engine import BacktestTrade, BacktestResult

logger = logging.getLogger(__name__)


class SlippageAwareBacktestEngine:

    def __init__(
        self,
        settings,
        initial_balance:  float = 10_000.0,
        broker_profile:   Optional[BrokerProfile] = None,
        broker_name:      str   = "ic_markets_raw",
    ):
        self.settings        = settings
        self.initial_balance = initial_balance
        self.balance         = initial_balance
        self.pip_value       = 10.0
        self.max_risk_pct    = 0.01

        # Use provided profile or look up by name
        if broker_profile:
            self.broker = broker_profile
        else:
            self.broker = BROKER_PROFILES.get(broker_name, BrokerProfile())

        self.slippage = SlippageSimulator(self.broker)
        logger.info(f"Broker profile: {self.broker.name}")

    def run(
        self,
        start_date:         datetime,
        end_date:           datetime,
        symbol:             str   = "EURUSD",
        timeframe:          str   = "M5",
        min_probability:    float = 0.65,
        min_confidence:     float = 0.70,
        sl_atr_multiplier:  float = 1.5,
        tp_rr_ratio:        float = 2.0,
    ) -> BacktestResult:

        logger.info(f"[Slippage Backtest] {symbol} {timeframe} | "
                    f"{start_date.date()} → {end_date.date()} | {self.broker.name}")

        events  = self._load_events(start_date, end_date)
        candles = self._load_candles(symbol, timeframe, start_date, end_date)

        if not events:
            events = self._demo_events(start_date, end_date)
        if candles.empty:
            candles = self._demo_candles(symbol, timeframe, start_date, end_date)

        logger.info(f"Events: {len(events)} | Candles: {len(candles)}")

        trades       = []
        equity_curve = [self.initial_balance]
        self.balance = self.initial_balance
        trade_id     = 0
        cost_log     = []   # track all costs for analysis

        for event in events:
            if abs(float(event.get("sentiment_score") or 0)) < 0.2:
                continue

            event_time   = event["timestamp"]
            post_candles = candles[candles["time"] >= event_time].head(24).copy()

            if len(post_candles) < 3:
                continue

            pred = self._predict(event)
            if pred["probability"] < min_probability:
                continue
            if pred["confidence"] < min_confidence:
                continue
            if pred["outcome"] == "neutral":
                continue

            # ── Entry ──────────────────────────────────────────
            entry_candle  = post_candles.iloc[0]
            ideal_entry   = float(entry_candle["close"])
            pip           = 0.0001 if "JPY" not in symbol else 0.01
            atr           = self._atr(candles, event_time)
            sl_pips       = max(atr * sl_atr_multiplier, 8.0)
            tp_pips       = sl_pips * tp_rr_ratio
            direction     = ("BUY" if pred["bullish_prob"] >= pred["bearish_prob"]
                             else "SELL")

            # Apply entry slippage (news events always have more slippage)
            fill_entry, entry_cost = self.slippage.adjust_entry(
                symbol, direction, ideal_entry, is_news_event=True
            )

            # Adjust SL/TP from actual fill price (not ideal)
            if direction == "BUY":
                sl = fill_entry - sl_pips * pip
                tp = fill_entry + tp_pips * pip
            else:
                sl = fill_entry + sl_pips * pip
                tp = fill_entry - tp_pips * pip

            lot      = self._lot_size(sl_pips)
            commission= self.slippage.commission_pips(symbol, lot)
            trade_id += 1

            trade = BacktestTrade(
                id=trade_id, symbol=symbol, direction=direction,
                entry_time=event_time, entry_price=fill_entry,
                stop_loss=sl, take_profit=tp, lot_size=lot,
                news_headline=(event.get("headline") or "")[:60],
                sentiment=float(event.get("sentiment_score") or 0),
            )

            # ── Simulate forward ───────────────────────────────
            trade, hold_candles = self._sim_trade_slippage(
                trade, post_candles, pip, symbol
            )

            # ── Deduct all costs ───────────────────────────────
            hold_nights = max(0, int(hold_candles * _candle_hours(timeframe) / 24))
            swap        = self.slippage.swap_pips(direction, hold_nights)
            total_cost  = entry_cost + commission + abs(swap)

            # Net pnl
            gross_pips  = trade.pnl_pips
            trade.pnl_pips = round(gross_pips - total_cost, 2)

            cost_log.append({
                "entry_cost": entry_cost,
                "commission": commission,
                "swap": abs(swap),
                "total_cost": total_cost,
                "gross_pips": gross_pips,
                "net_pips":   trade.pnl_pips,
            })

            self.balance += trade.pnl_pips * self.pip_value * lot
            equity_curve.append(round(self.balance, 2))

            # Update status based on net pnl
            if trade.pnl_pips > 0:
                trade.status = "win"
            elif trade.pnl_pips < 0:
                trade.status = "loss"
            else:
                trade.status = "breakeven"

            trades.append(trade)

        result = self._metrics(trades, equity_curve)
        self._log_cost_summary(cost_log)
        return result

    def _sim_trade_slippage(
        self, t: BacktestTrade, candles: pd.DataFrame, pip: float, symbol: str
    ):
        """Walk forward through candles, apply exit slippage when SL/TP hit."""
        candles_seen = 0

        for _, c in candles.iterrows():
            candles_seen += 1
            if t.direction == "BUY":
                if float(c["low"]) <= t.stop_loss:
                    # SL hit — fill with slippage (can be worse than SL price)
                    ideal_exit, exit_cost = self.slippage.adjust_exit(
                        symbol, t.direction, t.stop_loss, is_sl_hit=True
                    )
                    t.exit_price = ideal_exit
                    t.pnl_pips   = (ideal_exit - t.entry_price) / pip
                    t.status     = "loss"
                    t.exit_time  = c["time"]
                    break
                if float(c["high"]) >= t.take_profit:
                    ideal_exit, exit_cost = self.slippage.adjust_exit(
                        symbol, t.direction, t.take_profit
                    )
                    t.exit_price = ideal_exit
                    t.pnl_pips   = (ideal_exit - t.entry_price) / pip
                    t.status     = "win"
                    t.exit_time  = c["time"]
                    break
            else:
                if float(c["high"]) >= t.stop_loss:
                    ideal_exit, exit_cost = self.slippage.adjust_exit(
                        symbol, t.direction, t.stop_loss, is_sl_hit=True
                    )
                    t.exit_price = ideal_exit
                    t.pnl_pips   = (t.entry_price - ideal_exit) / pip
                    t.status     = "loss"
                    t.exit_time  = c["time"]
                    break
                if float(c["low"]) <= t.take_profit:
                    ideal_exit, exit_cost = self.slippage.adjust_exit(
                        symbol, t.direction, t.take_profit
                    )
                    t.exit_price = ideal_exit
                    t.pnl_pips   = (t.entry_price - ideal_exit) / pip
                    t.status     = "win"
                    t.exit_time  = c["time"]
                    break

        if t.status == "open" and not candles.empty:
            last = candles.iloc[-1]
            ideal_exit, _ = self.slippage.adjust_exit(
                symbol, t.direction, float(last["close"])
            )
            t.exit_price  = ideal_exit
            t.exit_time   = last["time"]
            raw_move      = (ideal_exit - t.entry_price) / pip
            t.pnl_pips    = round(raw_move if t.direction == "BUY" else -raw_move, 1)
            t.status      = "win" if t.pnl_pips > 0 else "loss" if t.pnl_pips < 0 else "breakeven"

        return t, candles_seen

    def _predict(self, event: Dict) -> Dict:
        s   = float(event.get("sentiment_score") or 0)
        c   = float(event.get("sentiment_conf")  or 0.5)
        imp = {"High":1.0,"Medium":0.6,"Low":0.3}.get(event.get("impact","Low"), 0.3)
        sig = min(abs(s) * c * imp, 1.0)
        pc  = round(min(0.35 + 0.4 * sig, 0.95), 4)
        pr  = round((1 - pc) * 0.6, 4)
        return {
            "outcome":      "confirmation" if pc > 0.5 else "neutral",
            "probability":  pc, "confidence": c,
            "class_probs":  {"confirmation":pc,"neutral":round(1-pc-pr,4),"rejection":pr},
            "bullish_prob": pc if s > 0 else pr,
            "bearish_prob": pc if s < 0 else pr,
        }

    def _atr(self, candles: pd.DataFrame, before: datetime, period: int = 14) -> float:
        pre = candles[candles["time"] < before].tail(period + 1)
        if len(pre) < 2:
            return 15.0
        tr = pd.DataFrame({
            "hl": pre["high"] - pre["low"],
            "hc": (pre["high"] - pre["close"].shift()).abs(),
            "lc": (pre["low"]  - pre["close"].shift()).abs(),
        }).max(axis=1)
        return round(float(tr.mean()) * 10_000, 1)

    def _lot_size(self, sl_pips: float) -> float:
        return round(max(0.01, min(
            self.balance * self.max_risk_pct / (sl_pips * self.pip_value), 5.0
        )), 2)

    def _log_cost_summary(self, cost_log: list):
        if not cost_log:
            return
        avg_entry = np.mean([c["entry_cost"] for c in cost_log])
        avg_comm  = np.mean([c["commission"] for c in cost_log])
        avg_total = np.mean([c["total_cost"] for c in cost_log])
        avg_gross = np.mean([c["gross_pips"] for c in cost_log])
        avg_net   = np.mean([c["net_pips"]   for c in cost_log])
        logger.info(f"Cost breakdown (per trade avg):")
        logger.info(f"  Entry slippage: {avg_entry:.2f}p | Commission: {avg_comm:.2f}p "
                    f"| Total cost: {avg_total:.2f}p")
        logger.info(f"  Gross pips: {avg_gross:+.2f}p → Net pips: {avg_net:+.2f}p")

    def _load_events(self, start, end):
        try:
            from database.db_connection import get_connection
            with get_connection() as conn:
                with conn.cursor() as cur:
                    cur.execute("""
                        SELECT * FROM news_events
                        WHERE timestamp BETWEEN %s AND %s
                          AND sentiment_score IS NOT NULL
                        ORDER BY timestamp ASC
                    """, (start, end))
                    return [dict(r) for r in cur.fetchall()]
        except Exception:
            return []

    def _load_candles(self, symbol, tf, start, end):
        try:
            from database.db_connection import get_connection
            with get_connection() as conn:
                df = pd.read_sql("""
                    SELECT time,open,high,low,close,volume FROM candles
                    WHERE symbol=%s AND timeframe=%s AND time BETWEEN %s AND %s
                    ORDER BY time ASC
                """, conn, params=(symbol, tf, start, end))
            df["time"] = pd.to_datetime(df["time"], utc=True)
            return df
        except Exception:
            return pd.DataFrame()

    def _demo_events(self, start, end):
        from backtesting.engine import BacktestEngine
        tmp = BacktestEngine(self.settings)
        return tmp._generate_demo_events(start, end)

    def _demo_candles(self, symbol, tf, start, end):
        from backtesting.engine import BacktestEngine
        tmp = BacktestEngine(self.settings)
        return tmp._generate_demo_candles(symbol, tf, start, end)

    def _metrics(self, trades, equity_curve) -> BacktestResult:
        from backtesting.engine import BacktestEngine
        tmp = BacktestEngine(self.settings)
        tmp.balance = self.balance
        return tmp._metrics(trades, equity_curve)


def _candle_hours(timeframe: str) -> float:
    return {"M1":1/60,"M5":5/60,"M15":15/60,"H1":1,"H4":4,"D1":24}.get(timeframe, 1)
