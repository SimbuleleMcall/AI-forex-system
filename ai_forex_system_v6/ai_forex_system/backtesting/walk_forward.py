"""
backtesting/walk_forward.py
Walk-forward optimization and validation.

What walk-forward testing is:
  Instead of training on ALL history and testing on the same data
  (which is cheating), you split time into windows:

  Window 1:  Train Jan-Jun  →  Test Jul
  Window 2:  Train Feb-Jul  →  Test Aug
  Window 3:  Train Mar-Aug  →  Test Sep
  ...

  Each test period uses only data the model has never seen.
  The combined test results are your TRUE out-of-sample performance.

  If the strategy is profitable across ALL windows, it generalizes.
  If it only works in some windows, you have curve-fitting.
"""

import logging
import os
from datetime import datetime, timezone, timedelta
from typing import List, Dict, Optional, Tuple
from dataclasses import dataclass, field

logger = logging.getLogger(__name__)


@dataclass
class WalkForwardWindow:
    window_id:      int
    train_start:    datetime
    train_end:      datetime
    test_start:     datetime
    test_end:       datetime
    train_result:   Optional[object] = None   # BacktestResult
    test_result:    Optional[object] = None   # BacktestResult
    best_params:    dict = field(default_factory=dict)


@dataclass
class WalkForwardReport:
    windows:            List[WalkForwardWindow]
    combined_win_rate:  float = 0.0
    combined_pf:        float = 0.0
    combined_pips:      float = 0.0
    combined_sharpe:    float = 0.0
    avg_max_drawdown:   float = 0.0
    consistency:        float = 0.0   # % of windows that were profitable
    verdict:            str   = ""


class WalkForwardEngine:

    def __init__(self, settings, broker_profile=None):
        self.settings       = settings
        self.broker_profile = broker_profile

    def run(
        self,
        total_months:   int   = 12,
        train_months:   int   = 4,
        test_months:    int   = 1,
        step_months:    int   = 1,
        symbol:         str   = "EURUSD",
        timeframe:      str   = "M5",
        param_grid:     Optional[dict] = None,
        initial_balance:float = 10_000.0,
    ) -> WalkForwardReport:
        """
        Run walk-forward optimization.

        Args:
            total_months: total historical period to cover
            train_months: length of each training window
            test_months:  length of each test window
            step_months:  how far to slide each window
            param_grid:   parameters to optimize (None = use defaults)
            symbol/timeframe: what to test on
        """
        if param_grid is None:
            param_grid = {
                "min_probability":   [0.60, 0.65, 0.70, 0.75],
                "sl_atr_multiplier": [1.2, 1.5, 2.0],
                "tp_rr_ratio":       [1.5, 2.0, 2.5],
            }

        windows  = self._build_windows(total_months, train_months, test_months, step_months)
        logger.info(f"Walk-forward: {len(windows)} windows | "
                    f"train={train_months}m test={test_months}m step={step_months}m")

        for w in windows:
            logger.info(f"\nWindow {w.window_id}: "
                        f"train {w.train_start.date()}→{w.train_end.date()} | "
                        f"test  {w.test_start.date()}→{w.test_end.date()}")

            # ── Optimize on training window ────────────────────
            best_params, train_result = self._optimize(
                w.train_start, w.train_end, symbol, timeframe,
                param_grid, initial_balance
            )
            w.best_params  = best_params
            w.train_result = train_result
            logger.info(f"  Best params: {best_params}")
            logger.info(f"  Train result: WR={train_result.win_rate}% "
                        f"PF={train_result.profit_factor} "
                        f"Pips={train_result.total_pips:+.0f}")

            # ── Test with best params (out-of-sample) ──────────
            test_result = self._run_single(
                w.test_start, w.test_end, symbol, timeframe,
                best_params, initial_balance, is_news_event_window=True
            )
            w.test_result = test_result
            logger.info(f"  Test result:  WR={test_result.win_rate}% "
                        f"PF={test_result.profit_factor} "
                        f"Pips={test_result.total_pips:+.0f}")

        return self._build_report(windows)

    # ── Optimization ──────────────────────────────────────────

    def _optimize(
        self,
        start: datetime, end: datetime,
        symbol: str, timeframe: str,
        param_grid: dict,
        balance: float,
    ) -> Tuple[dict, object]:
        """Grid search over param_grid on the training window."""
        from itertools import product

        keys   = list(param_grid.keys())
        values = list(param_grid.values())
        combos = list(product(*values))

        best_result = None
        best_params = {}
        best_score  = float("-inf")

        logger.info(f"  Optimizing {len(combos)} parameter combinations...")

        for combo in combos:
            params = dict(zip(keys, combo))
            try:
                result = self._run_single(start, end, symbol, timeframe, params, balance)
            except Exception as e:
                logger.debug(f"Combo {params} failed: {e}")
                continue

            # Score: profit factor × win rate (penalise high drawdown)
            score = result.profit_factor * (result.win_rate / 100) * \
                    max(0.1, 1 - result.max_drawdown / 100)

            if score > best_score and result.total_trades >= 5:
                best_score  = score
                best_result = result
                best_params = params

        if best_result is None:
            # Fallback to defaults
            best_params = {k: v[len(v)//2] for k, v in param_grid.items()}
            best_result = self._run_single(start, end, symbol, timeframe, best_params, balance)

        return best_params, best_result

    def _run_single(
        self,
        start:    datetime,
        end:      datetime,
        symbol:   str,
        timeframe:str,
        params:   dict,
        balance:  float,
        is_news_event_window: bool = False,
    ) -> object:
        """Run one backtest window with given parameters."""
        from backtesting.engine_slippage import SlippageAwareBacktestEngine

        engine = SlippageAwareBacktestEngine(
            self.settings,
            initial_balance=balance,
            broker_profile=self.broker_profile,
        )
        return engine.run(
            start_date=start,
            end_date=end,
            symbol=symbol,
            timeframe=timeframe,
            **params,
        )

    # ── Window builder ────────────────────────────────────────

    def _build_windows(
        self,
        total_months: int,
        train_months: int,
        test_months:  int,
        step_months:  int,
    ) -> List[WalkForwardWindow]:
        windows = []
        end     = datetime.now(timezone.utc)
        start   = end - timedelta(days=30 * total_months)
        wid     = 1
        cursor  = start

        while True:
            train_start = cursor
            train_end   = cursor + timedelta(days=30 * train_months)
            test_start  = train_end
            test_end    = test_start + timedelta(days=30 * test_months)

            if test_end > end:
                break

            windows.append(WalkForwardWindow(
                window_id=wid,
                train_start=train_start, train_end=train_end,
                test_start=test_start,  test_end=test_end,
            ))
            cursor += timedelta(days=30 * step_months)
            wid    += 1

        return windows

    # ── Report ────────────────────────────────────────────────

    def _build_report(self, windows: List[WalkForwardWindow]) -> WalkForwardReport:
        test_results = [w.test_result for w in windows if w.test_result]
        if not test_results:
            return WalkForwardReport(windows=windows, verdict="NO DATA")

        profitable_windows = sum(1 for r in test_results if r.total_pips > 0)
        consistency        = profitable_windows / len(test_results)

        all_pips  = sum(r.total_pips   for r in test_results)
        avg_wr    = sum(r.win_rate      for r in test_results) / len(test_results)
        avg_pf    = sum(r.profit_factor for r in test_results) / len(test_results)
        avg_dd    = sum(r.max_drawdown  for r in test_results) / len(test_results)

        # Sharpe across window pip returns
        import numpy as np
        pip_series = [r.total_pips for r in test_results]
        sharpe = (np.mean(pip_series) / np.std(pip_series) * np.sqrt(12)
                  if np.std(pip_series) > 0 else 0)

        if avg_pf >= 1.3 and consistency >= 0.70 and avg_wr >= 50:
            verdict = "ROBUST — strategy generalizes well"
        elif avg_pf >= 1.0 and consistency >= 0.55:
            verdict = "BORDERLINE — needs more data or refinement"
        else:
            verdict = "CURVE-FITTED — does not generalize, do not trade live"

        return WalkForwardReport(
            windows=windows,
            combined_win_rate=round(avg_wr,   2),
            combined_pf=      round(avg_pf,   2),
            combined_pips=    round(all_pips,  1),
            combined_sharpe=  round(sharpe,    2),
            avg_max_drawdown= round(avg_dd,    2),
            consistency=      round(consistency * 100, 1),
            verdict=verdict,
        )
