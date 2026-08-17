"""
backtesting/run_backtest.py
Runs the backtest and prints a full report + saves an HTML chart.

Run:
  python -m backtesting.run_backtest
  python -m backtesting.run_backtest --symbol GBPUSD --months 6
"""

import sys
import os
import argparse
import logging
import json
import math
from datetime import datetime, timezone, timedelta

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)

# ── Colors ────────────────────────────────────────────────────
G = "\033[92m"; R = "\033[91m"; Y = "\033[93m"; C = "\033[96m"; B = "\033[1m"; N = "\033[0m"

def run(symbol="EURUSD", timeframe="M5", months=3,
        min_prob=0.65, min_conf=0.70, sl_mult=1.5, rr=2.0, balance=10_000.0):

    sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

    from config.settings import Settings
    from backtesting.engine import BacktestEngine

    settings   = Settings()
    end_date   = datetime.now(timezone.utc)
    start_date = end_date - timedelta(days=30 * months)

    engine = BacktestEngine(settings, initial_balance=balance)
    result = engine.run(
        start_date=start_date, end_date=end_date,
        symbol=symbol, timeframe=timeframe,
        min_probability=min_prob, min_confidence=min_conf,
        sl_atr_multiplier=sl_mult, tp_rr_ratio=rr,
    )

    _print_report(result, symbol, timeframe, start_date, end_date, balance)
    _save_html_report(result, symbol, timeframe, start_date, end_date, balance)

    return result


def _print_report(r, symbol, timeframe, start, end, balance):
    print(f"\n{B}{'━'*56}")
    print(f"   BACKTEST REPORT")
    print(f"   {symbol} {timeframe}  |  {start.date()} → {end.date()}")
    print(f"{'━'*56}{N}\n")

    print(f"  {B}Overview{N}")
    print(f"  {'Total trades':<22} {r.total_trades}")
    print(f"  {'Starting balance':<22} ${balance:,.2f}")
    print(f"  {'Final balance':<22} ${r.final_balance:,.2f}")
    ret = ((r.final_balance - balance) / balance * 100)
    col = G if ret >= 0 else R
    print(f"  {'Return':<22} {col}{ret:+.2f}%{N}")
    print()

    print(f"  {B}Performance{N}")
    wc = G if r.win_rate >= 55 else Y if r.win_rate >= 45 else R
    print(f"  {'Win rate':<22} {wc}{r.win_rate}%{N}  ({r.wins}W / {r.losses}L / {r.breakevens}BE)")
    print(f"  {'Total pips':<22} {r.total_pips:+.1f}")
    print(f"  {'Avg win':<22} +{r.avg_win_pips} pips")
    print(f"  {'Avg loss':<22} -{r.avg_loss_pips} pips")
    print(f"  {'Expectancy':<22} {r.expectancy:+.1f} pips/trade")
    print()

    print(f"  {B}Risk Metrics{N}")
    pfc = G if r.profit_factor >= 1.5 else Y if r.profit_factor >= 1.0 else R
    print(f"  {'Profit factor':<22} {pfc}{r.profit_factor}{N}")
    src = G if r.sharpe_ratio >= 1.0 else Y if r.sharpe_ratio >= 0.5 else R
    print(f"  {'Sharpe ratio':<22} {src}{r.sharpe_ratio}{N}")
    ddc = G if r.max_drawdown < 10 else Y if r.max_drawdown < 20 else R
    print(f"  {'Max drawdown':<22} {ddc}-{r.max_drawdown}%{N}")
    print()

    if r.trades:
        print(f"  {B}Last 5 Trades{N}")
        print(f"  {'#':<4} {'Direction':<8} {'Entry':<10} {'Exit':<10} {'Pips':>8} {'Status'}")
        print(f"  {'─'*56}")
        for t in r.trades[-5:]:
            ep = f"{t.entry_price:.5f}" if t.entry_price else "?"
            xp = f"{t.exit_price:.5f}"  if t.exit_price  else "?"
            col = G if t.status=="win" else R if t.status=="loss" else Y
            print(f"  {t.id:<4} {t.direction:<8} {ep:<10} {xp:<10} {col}{t.pnl_pips:>+8.1f}{N}  {col}{t.status}{N}")

    verdict = f"{G}PROMISING{N}" if r.profit_factor>1.3 and r.win_rate>50 else \
              f"{Y}BORDERLINE{N}" if r.profit_factor>1.0 else f"{R}NEEDS WORK{N}"
    print(f"\n  {B}Verdict:{N} {verdict}")
    print(f"\n  Report saved: backtesting/report.html\n")


def _save_html_report(r, symbol, timeframe, start, end, balance):
    equity_json = json.dumps(r.equity_curve)
    trades_json = json.dumps([{
        "id": t.id, "dir": t.direction, "pnl": t.pnl_pips,
        "status": t.status, "headline": t.news_headline,
        "sentiment": t.sentiment,
    } for t in r.trades])

    ret     = round((r.final_balance - balance) / balance * 100, 2)
    ret_col = "#00e676" if ret >= 0 else "#ff4444"
    pf_col  = "#00e676" if r.profit_factor >= 1.5 else "#ffab00" if r.profit_factor >= 1.0 else "#ff4444"
    wr_col  = "#00e676" if r.win_rate >= 55 else "#ffab00" if r.win_rate >= 45 else "#ff4444"

    html = f"""<!DOCTYPE html>
<html><head><meta charset="UTF-8">
<title>Backtest Report — {symbol}</title>
<script src="https://cdnjs.cloudflare.com/ajax/libs/Chart.js/4.4.1/chart.umd.min.js"></script>
<style>
  *{{box-sizing:border-box;margin:0;padding:0}}
  body{{background:#0a0c0f;color:#c8d4e3;font-family:'Segoe UI',sans-serif;font-size:14px;padding:24px}}
  h1{{font-size:18px;color:#e0eaf5;margin-bottom:4px}}
  .sub{{color:#506070;font-size:12px;margin-bottom:24px}}
  .grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:12px;margin-bottom:24px}}
  .card{{background:#111418;border:1px solid #1e2329;border-radius:6px;padding:16px;border-left:3px solid var(--accent,#40c4ff)}}
  .card-label{{font-size:10px;text-transform:uppercase;letter-spacing:.1em;color:#506070;margin-bottom:6px}}
  .card-value{{font-size:22px;font-weight:600;color:var(--accent,#c8d4e3)}}
  .chart-box{{background:#111418;border:1px solid #1e2329;border-radius:6px;padding:18px;margin-bottom:16px}}
  .chart-title{{font-size:11px;text-transform:uppercase;letter-spacing:.1em;color:#506070;margin-bottom:14px}}
  table{{width:100%;border-collapse:collapse;font-size:12px}}
  th{{color:#506070;text-align:left;padding:8px 12px;border-bottom:1px solid #1e2329;font-weight:500}}
  td{{padding:8px 12px;border-bottom:1px solid #111418}}
  tr:hover td{{background:rgba(255,255,255,.02)}}
  .win{{color:#00e676}} .loss{{color:#ff4444}} .be{{color:#ffab00}}
</style>
</head><body>
<h1>Backtest Report — {symbol} {timeframe}</h1>
<div class="sub">{start.date()} → {end.date()} &nbsp;|&nbsp; Starting balance: ${balance:,.0f}</div>

<div class="grid">
  <div class="card" style="--accent:{ret_col}"><div class="card-label">Return</div><div class="card-value">{ret:+.2f}%</div></div>
  <div class="card" style="--accent:#40c4ff"><div class="card-label">Total Trades</div><div class="card-value">{r.total_trades}</div></div>
  <div class="card" style="--accent:{wr_col}"><div class="card-label">Win Rate</div><div class="card-value">{r.win_rate}%</div></div>
  <div class="card" style="--accent:{pf_col}"><div class="card-label">Profit Factor</div><div class="card-value">{r.profit_factor}</div></div>
  <div class="card" style="--accent:#b388ff"><div class="card-label">Sharpe Ratio</div><div class="card-value">{r.sharpe_ratio}</div></div>
  <div class="card" style="--accent:#ff4444"><div class="card-label">Max Drawdown</div><div class="card-value">{r.max_drawdown}%</div></div>
  <div class="card" style="--accent:#40c4ff"><div class="card-label">Total Pips</div><div class="card-value">{r.total_pips:+.0f}</div></div>
  <div class="card" style="--accent:#00c853"><div class="card-label">Expectancy</div><div class="card-value">{r.expectancy:+.1f}</div></div>
</div>

<div class="chart-box">
  <div class="chart-title">Equity Curve</div>
  <canvas id="equity" height="80"></canvas>
</div>

<div class="chart-box">
  <div class="chart-title">Trade P&L Distribution (pips)</div>
  <canvas id="pnl" height="60"></canvas>
</div>

<div class="chart-box">
  <div class="chart-title">Trade Log</div>
  <table><thead><tr>
    <th>#</th><th>Direction</th><th>Headline</th>
    <th>Sentiment</th><th>Pips</th><th>Status</th>
  </tr></thead>
  <tbody id="trade-tbody"></tbody></table>
</div>

<script>
const equity = {equity_json};
const trades = {trades_json};

// Equity chart
new Chart(document.getElementById('equity'),{{
  type:'line',
  data:{{
    labels: equity.map((_,i)=>i),
    datasets:[{{
      data: equity,
      borderColor:'#40c4ff',
      borderWidth:1.5,
      fill:true,
      backgroundColor:'rgba(64,196,255,0.08)',
      pointRadius:0,
      tension:0.3,
    }}]
  }},
  options:{{
    responsive:true,plugins:{{legend:{{display:false}}}},
    scales:{{
      x:{{display:false}},
      y:{{grid:{{color:'#1e2329'}},ticks:{{color:'#506070',callback:v=>'$'+v.toLocaleString()}}}}
    }}
  }}
}});

// PnL bar chart
new Chart(document.getElementById('pnl'),{{
  type:'bar',
  data:{{
    labels: trades.map(t=>t.id),
    datasets:[{{
      data: trades.map(t=>t.pnl),
      backgroundColor: trades.map(t=>t.pnl>0?'rgba(0,230,118,0.7)':t.pnl<0?'rgba(255,68,68,0.7)':'rgba(80,96,112,0.5)'),
      borderWidth:0, borderRadius:2,
    }}]
  }},
  options:{{
    responsive:true,plugins:{{legend:{{display:false}}}},
    scales:{{
      x:{{display:false}},
      y:{{grid:{{color:'#1e2329'}},ticks:{{color:'#506070'}}}}
    }}
  }}
}});

// Trade log
const tbody = document.getElementById('trade-tbody');
trades.forEach(t=>{{
  const cls = t.status==='win'?'win':t.status==='loss'?'loss':'be';
  const sign = t.pnl>0?'+':'';
  tbody.innerHTML += `<tr>
    <td>${{t.id}}</td>
    <td style="color:${{t.dir==='BUY'?'#00e676':'#ff4444'}}">${{t.dir}}</td>
    <td style="color:#8899aa;max-width:300px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${{t.headline}}</td>
    <td style="color:${{t.sentiment>0?'#00e676':t.sentiment<0?'#ff4444':'#506070'}}">${{t.sentiment.toFixed(2)}}</td>
    <td class="${{cls}}">${{sign}}${{t.pnl.toFixed(1)}}</td>
    <td class="${{cls}}">${{t.status}}</td>
  </tr>`;
}});
</script>
</body></html>"""

    os.makedirs("backtesting", exist_ok=True)
    with open("backtesting/report.html", "w") as f:
        f.write(html)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--symbol",    default="EURUSD")
    ap.add_argument("--timeframe", default="M5")
    ap.add_argument("--months",    type=int,   default=3)
    ap.add_argument("--balance",   type=float, default=10_000)
    ap.add_argument("--min-prob",  type=float, default=0.65)
    ap.add_argument("--min-conf",  type=float, default=0.70)
    ap.add_argument("--sl-mult",   type=float, default=1.5)
    ap.add_argument("--rr",        type=float, default=2.0)
    args = ap.parse_args()
    run(symbol=args.symbol, timeframe=args.timeframe, months=args.months,
        balance=args.balance, min_prob=args.min_prob, min_conf=args.min_conf,
        sl_mult=args.sl_mult, rr=args.rr)
