"""
backtesting/engine.py
Event-driven backtesting engine for the AI Forex Sentiment strategy.
Run: python -m backtesting.run_backtest
"""

import logging
import pandas as pd
import numpy as np
from datetime import datetime, timezone, timedelta
from typing import List, Dict, Optional
from dataclasses import dataclass, field

logger = logging.getLogger(__name__)


@dataclass
class BacktestTrade:
    id:           int
    symbol:       str
    direction:    str
    entry_time:   datetime
    entry_price:  float
    stop_loss:    float
    take_profit:  float
    lot_size:     float
    news_headline:str   = ""
    sentiment:    float = 0.0
    pattern:      str   = ""
    exit_time:    Optional[datetime] = None
    exit_price:   Optional[float]    = None
    pnl_pips:     float = 0.0
    status:       str   = "open"


@dataclass
class BacktestResult:
    total_trades:  int   = 0
    wins:          int   = 0
    losses:        int   = 0
    breakevens:    int   = 0
    win_rate:      float = 0.0
    total_pips:    float = 0.0
    avg_win_pips:  float = 0.0
    avg_loss_pips: float = 0.0
    profit_factor: float = 0.0
    sharpe_ratio:  float = 0.0
    max_drawdown:  float = 0.0
    expectancy:    float = 0.0
    final_balance: float = 0.0
    trades:        List[BacktestTrade] = field(default_factory=list)
    equity_curve:  List[float]        = field(default_factory=list)


class BacktestEngine:
    def __init__(self, settings, initial_balance: float = 10_000.0):
        self.settings        = settings
        self.initial_balance = initial_balance
        self.balance         = initial_balance
        self.pip_value       = 10.0
        self.max_risk_pct    = 0.01

    def run(
        self,
        start_date:        datetime,
        end_date:          datetime,
        symbol:            str   = "EURUSD",
        timeframe:         str   = "M5",
        min_probability:   float = 0.65,
        min_confidence:    float = 0.70,
        sl_atr_multiplier: float = 1.5,
        tp_rr_ratio:       float = 2.0,
    ) -> BacktestResult:
        logger.info(f"Backtest: {symbol} {timeframe} | {start_date.date()} to {end_date.date()}")

        events  = self._load_news_events(start_date, end_date)
        candles = self._load_candles(symbol, timeframe, start_date, end_date)

        if not events:
            logger.warning("No events — using demo data")
            events = self._generate_demo_events(start_date, end_date)

        if candles.empty:
            logger.warning("No candles — using demo data")
            candles = self._generate_demo_candles(symbol, timeframe, start_date, end_date)

        logger.info(f"Loaded {len(events)} events, {len(candles)} candles")

        trades       = []
        equity_curve = [self.initial_balance]
        self.balance = self.initial_balance
        trade_id     = 0

        for event in events:
            if abs(float(event.get("sentiment_score") or 0)) < 0.2:
                continue

            event_time   = event["timestamp"]
            post_candles = self._candles_after(candles, event_time, n=24)
            if len(post_candles) < 3:
                continue

            pred = self._simulate_prediction(event)

            if pred["probability"] < min_probability:
                continue
            if pred["confidence"] < min_confidence:
                continue
            if pred["outcome"] == "neutral":
                continue

            entry_candle = post_candles.iloc[0]
            entry_price  = float(entry_candle["close"])
            pip          = 0.0001 if "JPY" not in symbol else 0.01
            atr          = self._atr(candles, event_time)
            sl_pips      = max(atr * sl_atr_multiplier, 8.0)
            tp_pips      = sl_pips * tp_rr_ratio
            direction    = "BUY" if pred["bullish_prob"] >= pred["bearish_prob"] else "SELL"

            if direction == "BUY":
                sl = entry_price - sl_pips * pip
                tp = entry_price + tp_pips * pip
            else:
                sl = entry_price + sl_pips * pip
                tp = entry_price - tp_pips * pip

            lot  = self._lot_size(sl_pips)
            trade_id += 1

            trade = BacktestTrade(
                id=trade_id, symbol=symbol, direction=direction,
                entry_time=event_time, entry_price=entry_price,
                stop_loss=sl, take_profit=tp, lot_size=lot,
                news_headline=(event.get("headline") or "")[:60],
                sentiment=float(event.get("sentiment_score") or 0),
                pattern=event.get("candle_pattern") or "",
            )

            trade = self._sim_trade(trade, post_candles, pip)
            self.balance += trade.pnl_pips * self.pip_value * trade.lot_size
            equity_curve.append(round(self.balance, 2))
            trades.append(trade)

        return self._metrics(trades, equity_curve)

    def _sim_trade(self, t: BacktestTrade, candles: pd.DataFrame, pip: float) -> BacktestTrade:
        for _, c in candles.iterrows():
            if t.direction == "BUY":
                if float(c["low"]) <= t.stop_loss:
                    t.exit_price = t.stop_loss
                    t.pnl_pips   = -round((t.entry_price - t.stop_loss) / pip, 1)
                    t.status     = "loss";  t.exit_time = c["time"]; break
                if float(c["high"]) >= t.take_profit:
                    t.exit_price = t.take_profit
                    t.pnl_pips   = round((t.take_profit - t.entry_price) / pip, 1)
                    t.status     = "win";   t.exit_time = c["time"]; break
            else:
                if float(c["high"]) >= t.stop_loss:
                    t.exit_price = t.stop_loss
                    t.pnl_pips   = -round((t.stop_loss - t.entry_price) / pip, 1)
                    t.status     = "loss";  t.exit_time = c["time"]; break
                if float(c["low"]) <= t.take_profit:
                    t.exit_price = t.take_profit
                    t.pnl_pips   = round((t.entry_price - t.take_profit) / pip, 1)
                    t.status     = "win";   t.exit_time = c["time"]; break

        if t.status == "open" and not candles.empty:
            last = candles.iloc[-1]
            t.exit_price = float(last["close"]); t.exit_time = last["time"]
            move = (float(last["close"]) - t.entry_price) / pip
            t.pnl_pips = round(move if t.direction == "BUY" else -move, 1)
            t.status = "win" if t.pnl_pips > 0 else "loss" if t.pnl_pips < 0 else "breakeven"
        return t

    def _simulate_prediction(self, event: Dict) -> Dict:
        s  = float(event.get("sentiment_score") or 0)
        c  = float(event.get("sentiment_conf")  or 0.5)
        i  = {"High":1.0,"Medium":0.6,"Low":0.3}.get(event.get("impact","Low"), 0.3)
        sig= min(abs(s) * c * i, 1.0)
        pc = round(min(0.35 + 0.4 * sig, 0.95), 4)
        pr = round((1 - pc) * 0.6, 4)
        pn = round(1 - pc - pr, 4)
        return {
            "outcome":      "confirmation" if pc > 0.5 else "neutral",
            "probability":  pc, "confidence": c,
            "class_probs":  {"confirmation":pc,"neutral":pn,"rejection":pr},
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
        return round(max(0.01, min(self.balance * self.max_risk_pct / (sl_pips * self.pip_value), 5.0)), 2)

    def _candles_after(self, candles: pd.DataFrame, t: datetime, n: int = 24) -> pd.DataFrame:
        return candles[candles["time"] >= t].head(n).copy()

    def _load_news_events(self, start, end):
        try:
            from database.db_connection import get_connection
            with get_connection() as conn:
                with conn.cursor() as cur:
                    cur.execute("""
                        SELECT ne.*, c.candle_pattern FROM news_events ne
                        LEFT JOIN correlations c ON c.news_id = ne.id AND c.reaction_window = 60
                        WHERE ne.timestamp BETWEEN %s AND %s AND ne.sentiment_score IS NOT NULL
                        ORDER BY ne.timestamp ASC
                    """, (start, end))
                    return [dict(r) for r in cur.fetchall()]
        except Exception:
            return []

    def _load_candles(self, symbol, timeframe, start, end):
        try:
            from database.db_connection import get_connection
            with get_connection() as conn:
                df = pd.read_sql("""
                    SELECT time,open,high,low,close,volume FROM candles
                    WHERE symbol=%s AND timeframe=%s AND time BETWEEN %s AND %s
                    ORDER BY time ASC
                """, conn, params=(symbol, timeframe, start, end))
            if not df.empty:
                df["time"] = pd.to_datetime(df["time"], utc=True)
            return df
        except Exception:
            return pd.DataFrame()

    def _generate_demo_events(self, start, end):
        items = [
            ("US CPI beats expectations",              "USD","High",   0.75,0.85),
            ("Fed signals rate cut pause",             "USD","High",  -0.60,0.80),
            ("ECB holds — Lagarde hawkish",            "EUR","High",   0.65,0.78),
            ("UK unemployment rises",                  "GBP","Medium",-0.55,0.70),
            ("NFP beats 250K vs 185K",                 "USD","High",   0.82,0.88),
            ("RBA surprises with hike",                "AUD","High",   0.70,0.82),
            ("US GDP revised lower",                   "USD","Medium",-0.48,0.65),
            ("BOE warns of persistent inflation",      "GBP","Medium", 0.52,0.68),
            ("Eurozone PMI contracts again",           "EUR","Medium",-0.58,0.72),
            ("FOMC: further tightening appropriate",   "USD","High",   0.71,0.83),
        ]
        events, i, t = [], 0, start
        while t <= end:
            if t.weekday() < 5:
                h = items[i % len(items)]
                events.append({"id":i+1,"headline":h[0],"timestamp":t,
                    "currency":h[1],"impact":h[2],"sentiment_score":h[3],"sentiment_conf":h[4],
                    "candle_pattern":np.random.choice(["momentum_bullish","bullish_engulfing",
                                                        "shooting_star_rejection","doji"])})
                i += 1
            t += timedelta(days=1)
        return events

    def _generate_demo_candles(self, symbol, timeframe, start, end):
        mins = {"M1":1,"M5":5,"M15":15,"H1":60,"H4":240}.get(timeframe, 60)
        seed = {"EURUSD":1.0850,"GBPUSD":1.2650,"USDJPY":149.5}.get(symbol, 1.1)
        rows = []; t, p = start, seed
        while t <= end:
            if t.weekday() < 5:
                o=p; c=round(o+np.random.normal(0,0.0003),5)
                rows.append({"time":t,"open":o,
                    "high":round(max(o,c)+abs(np.random.normal(0,0.0001)),5),
                    "low": round(min(o,c)-abs(np.random.normal(0,0.0001)),5),
                    "close":c,"volume":np.random.randint(500,5000)})
                p = c
            t += timedelta(minutes=mins)
        return pd.DataFrame(rows)

    def _metrics(self, trades, equity_curve) -> BacktestResult:
        if not trades:
            return BacktestResult()
        wins   = [t for t in trades if t.status == "win"]
        losses = [t for t in trades if t.status == "loss"]
        beven  = [t for t in trades if t.status == "breakeven"]
        tp     = sum(t.pnl_pips for t in trades)
        wp     = sum(t.pnl_pips for t in wins)
        lp     = abs(sum(t.pnl_pips for t in losses))
        wr     = len(wins)/len(trades) if trades else 0
        aw     = wp/len(wins)   if wins   else 0
        al     = lp/len(losses) if losses else 0
        pf     = wp/lp          if lp > 0 else 999.0
        exp    = wr*aw - (1-wr)*al
        eq     = np.array(equity_curve)
        peak   = np.maximum.accumulate(eq)
        dd     = (eq-peak)/peak*100
        mdd    = abs(float(dd.min()))
        s      = pd.Series([t.pnl_pips for t in trades])
        sharpe = float(s.mean()/s.std()*np.sqrt(252)) if s.std() > 0 else 0
        return BacktestResult(
            total_trades=len(trades), wins=len(wins), losses=len(losses), breakevens=len(beven),
            win_rate=round(wr*100,2), total_pips=round(tp,1),
            avg_win_pips=round(aw,1), avg_loss_pips=round(al,1),
            profit_factor=round(pf,2), sharpe_ratio=round(sharpe,2),
            max_drawdown=round(mdd,2), expectancy=round(exp,1),
            final_balance=round(self.balance,2),
            trades=trades, equity_curve=equity_curve,
        )
