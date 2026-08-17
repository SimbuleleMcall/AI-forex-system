"""
backtesting/slippage.py
Realistic slippage, spread, and commission simulation.

Why this matters:
  A backtest without slippage is a lie.
  On news events, spread can spike from 1 pip to 10-20 pips.
  Market orders fill at ask (buy) or bid (sell), not mid.
  Commission is deducted per trade regardless of outcome.

This module simulates all of that so backtest results
match what you would actually get with a real broker.
"""

import numpy as np
from dataclasses import dataclass
from typing import Optional


@dataclass
class BrokerProfile:
    """
    Realistic broker cost parameters.
    Default values match IC Markets / Pepperstone raw spread accounts.
    """
    name: str = "IC Markets Raw"

    # Normal spread (pips) per symbol
    normal_spread: dict = None

    # News spike multiplier: spread × this during high-impact events
    news_spread_multiplier: float = 4.0

    # Slippage range (pips) — random draw from [min, max]
    slippage_min_pips: float = 0.2
    slippage_max_pips: float = 1.5

    # Extra slippage on news events
    news_slippage_min_pips: float = 1.0
    news_slippage_max_pips: float = 8.0

    # Commission per standard lot (round trip, USD)
    commission_per_lot: float = 7.0   # IC Markets Raw: $3.50 each way = $7 RT

    # Swap (rollover) per night per lot (pips) — approximate
    swap_long_pips:  float = -0.5
    swap_short_pips: float = -0.3

    def __post_init__(self):
        if self.normal_spread is None:
            self.normal_spread = {
                "EURUSD": 0.1,
                "GBPUSD": 0.2,
                "USDJPY": 0.1,
                "AUDUSD": 0.2,
                "USDCAD": 0.3,
                "DEFAULT": 0.5,
            }


# Pre-built broker profiles
BROKER_PROFILES = {
    "ic_markets_raw": BrokerProfile(
        name="IC Markets Raw",
        news_spread_multiplier=4.0,
        slippage_min_pips=0.2, slippage_max_pips=1.5,
        news_slippage_min_pips=1.0, news_slippage_max_pips=8.0,
        commission_per_lot=7.0,
    ),
    "pepperstone_razor": BrokerProfile(
        name="Pepperstone Razor",
        news_spread_multiplier=3.5,
        slippage_min_pips=0.2, slippage_max_pips=1.2,
        news_slippage_min_pips=0.8, news_slippage_max_pips=6.0,
        commission_per_lot=7.0,
    ),
    "standard_account": BrokerProfile(
        name="Standard Account (no commission)",
        normal_spread={
            "EURUSD": 1.2, "GBPUSD": 1.5, "USDJPY": 1.3,
            "AUDUSD": 1.4, "USDCAD": 1.8, "DEFAULT": 2.0,
        },
        news_spread_multiplier=5.0,
        slippage_min_pips=0.5, slippage_max_pips=2.0,
        news_slippage_min_pips=2.0, news_slippage_max_pips=12.0,
        commission_per_lot=0.0,
    ),
    "conservative": BrokerProfile(
        name="Conservative (worst case)",
        normal_spread={
            "EURUSD": 0.5, "GBPUSD": 0.8, "USDJPY": 0.5,
            "AUDUSD": 0.7, "USDCAD": 0.8, "DEFAULT": 1.0,
        },
        news_spread_multiplier=6.0,
        slippage_min_pips=0.5, slippage_max_pips=3.0,
        news_slippage_min_pips=2.0, news_slippage_max_pips=15.0,
        commission_per_lot=7.0,
    ),
}


class SlippageSimulator:
    """
    Adjusts entry/exit prices for realistic trading costs.
    """

    def __init__(self, broker: BrokerProfile = None, seed: int = 42):
        self.broker = broker or BrokerProfile()
        self.rng    = np.random.default_rng(seed)

    def adjust_entry(
        self,
        symbol:     str,
        direction:  str,    # "BUY" or "SELL"
        ideal_price:float,
        is_news_event: bool = False,
    ) -> tuple:
        """
        Apply spread + slippage to entry price.

        Returns (actual_fill_price, total_cost_pips)
        """
        pip    = _pip(symbol)
        spread = self._spread(symbol, is_news_event)
        slip   = self._slippage(is_news_event)

        # BUY: we pay ask = mid + half spread + slippage (adverse)
        # SELL: we get bid = mid - half spread - slippage (adverse)
        if direction == "BUY":
            fill = ideal_price + (spread / 2 + slip) * pip
        else:
            fill = ideal_price - (spread / 2 + slip) * pip

        total_cost_pips = spread / 2 + slip
        return round(fill, 5), round(total_cost_pips, 2)

    def adjust_exit(
        self,
        symbol:     str,
        direction:  str,
        ideal_price:float,
        is_sl_hit:  bool = False,     # SL hits = more slippage on news
        is_news_event: bool = False,
    ) -> tuple:
        """
        Apply spread + slippage to exit price.

        Returns (actual_fill_price, total_cost_pips)
        """
        pip    = _pip(symbol)
        # SL hits on news events get extra slippage
        slip   = self._slippage(is_news_event or is_sl_hit)
        spread = self._spread(symbol, is_news_event)

        # Closing a BUY = selling at bid = below mid
        # Closing a SELL = buying at ask = above mid
        if direction == "BUY":
            fill = ideal_price - (spread / 2 + slip) * pip
        else:
            fill = ideal_price + (spread / 2 + slip) * pip

        total_cost_pips = spread / 2 + slip
        return round(fill, 5), round(total_cost_pips, 2)

    def commission_pips(self, symbol: str, lot_size: float) -> float:
        """Convert dollar commission to pips for a given lot size."""
        if self.broker.commission_per_lot == 0:
            return 0.0
        # $10 per pip per standard lot for major pairs
        pip_value = 10.0
        cost_usd  = self.broker.commission_per_lot * lot_size
        return round(cost_usd / (pip_value * lot_size), 2)

    def swap_pips(self, direction: str, nights: int) -> float:
        """Calculate overnight swap cost in pips."""
        rate = (self.broker.swap_long_pips if direction == "BUY"
                else self.broker.swap_short_pips)
        return round(rate * nights, 2)

    def total_cost_pips(
        self,
        symbol:        str,
        direction:     str,
        lot_size:      float,
        is_news_event: bool = False,
        hold_nights:   int  = 0,
    ) -> float:
        """
        Total round-trip cost in pips:
          entry slippage + exit slippage + commission + swap
        """
        _, entry_cost = self.adjust_entry(symbol, direction, 1.0, is_news_event)
        _, exit_cost  = self.adjust_exit(symbol, direction, 1.0, False, is_news_event)
        commission    = self.commission_pips(symbol, lot_size)
        swap          = self.swap_pips(direction, hold_nights)
        return round(entry_cost + exit_cost + commission + abs(swap), 2)

    # ── Private ───────────────────────────────────────────────

    def _spread(self, symbol: str, is_news: bool) -> float:
        base = self.broker.normal_spread.get(symbol,
               self.broker.normal_spread.get("DEFAULT", 0.5))
        if is_news:
            # Spread spikes are not uniform — use a log-normal distribution
            mult = self.rng.lognormal(
                mean=np.log(self.broker.news_spread_multiplier),
                sigma=0.4
            )
            return base * mult
        return base

    def _slippage(self, is_news: bool) -> float:
        if is_news:
            return self.rng.uniform(
                self.broker.news_slippage_min_pips,
                self.broker.news_slippage_max_pips
            )
        return self.rng.uniform(
            self.broker.slippage_min_pips,
            self.broker.slippage_max_pips
        )


def _pip(symbol: str) -> float:
    return 0.01 if "JPY" in symbol else 0.0001
