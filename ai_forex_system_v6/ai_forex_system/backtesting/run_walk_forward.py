"""
backtesting/run_walk_forward.py
Runs the full walk-forward optimization with slippage and prints a complete report.

Run:
  python -m backtesting.run_walk_forward
  python -m backtesting.run_walk_forward --months 12 --train 4 --test 1 --broker ic_markets_raw
  python -m backtesting.run_walk_forward --broker conservative   # worst case
"""

import sys
import os
import argparse
import logging
import json
from datetime import datetime, timezone, timedelta

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)

G = "\033[92m"; R = "\033[91m"; Y = "\033[93m"; C = "\033[96m"; B = "\033[1m"; N = "\033[0m"


def run(symbol="EURUSD", timeframe="M5", total_months=12,
        train_months=4, test_months=1, step_months=1,
        broker_name="ic_markets_raw", balance=10_000.0):

    sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

    from config.settings import Settings
    from backtesting.slippage import BROKER_PROFILES
    from backtesting.walk_forward import WalkForwardEngine

    settings = Settings()
    broker   = BROKER_PROFILES.get(broker_name, list(BROKER_PROFILES.values())[0])

    print(f"\n{B}{'━'*60}")
    print(f"   Walk-Forward Backtest + Slippage Simulation")
    print(f"   {symbol} {timeframe}  |  {broker.name}")
    print(f"{'━'*60}{N}")
    print(f"  Total period : {total_months} months")
    print(f"  Train window : {train_months} months")
    print(f"  Test window  : {test_months} month(s)")
    print(f"  Step         : {step_months} month(s)")
    print(f"  Balance      : ${balance:,.0f}\n")

    engine = WalkForwardEngine(settings, broker_profile=broker)
    report = engine.run(
        total_months=total_months, train_months=train_months,
        test_months=test_months, step_months=step_months,
        symbol=symbol, timeframe=timeframe, initial_balance=balance,
    )

    _print_report(report, symbol, broker.name)
    _save_html(report, symbol, timeframe, broker.name, balance)
    return report


def _print_report(report, symbol, broker_name):
    print(f"\n{B}{'━'*60}")
    print(f"   OUT-OF-SAMPLE RESULTS (Walk-Forward)")
    print(f"{'━'*60}{N}\n")

    # Per-window table
    print(f"  {B}{'Win':>3}  {'Train period':<22} {'Test period':<22} "
          f"{'WR':>6} {'PF':>5} {'Pips':>7} {'DD':>6}{N}")
    print(f"  {'─'*70}")

    for w in report.windows:
        r = w.test_result
        if not r:
            continue
        wrc = G if r.win_rate >= 55 else Y if r.win_rate >= 45 else R
        pfc = G if r.profit_factor >= 1.3 else Y if r.profit_factor >= 1.0 else R
        pip_c = G if r.total_pips > 0 else R
        print(
            f"  {w.window_id:>3}  "
            f"{w.train_start.strftime('%b%y')}-{w.train_end.strftime('%b%y'):<17}"
            f"{w.test_start.strftime('%b%y')}-{w.test_end.strftime('%b%y'):<17}"
            f"{wrc}{r.win_rate:>5.1f}%{N}  "
            f"{pfc}{r.profit_factor:>4.2f}{N}  "
            f"{pip_c}{r.total_pips:>+6.0f}p{N}  "
            f"{r.max_drawdown:>5.1f}%"
        )

    print(f"\n  {B}Combined Out-of-Sample Metrics{N}")
    print(f"  {'─'*40}")

    wr_c  = G if report.combined_win_rate >= 55 else Y if report.combined_win_rate >= 45 else R
    pf_c  = G if report.combined_pf >= 1.3 else Y if report.combined_pf >= 1.0 else R
    pip_c = G if report.combined_pips > 0 else R
    con_c = G if report.consistency >= 70 else Y if report.consistency >= 55 else R

    print(f"  {'Win rate':<25} {wr_c}{report.combined_win_rate}%{N}")
    print(f"  {'Profit factor':<25} {pf_c}{report.combined_pf}{N}")
    print(f"  {'Total pips (OOS)':<25} {pip_c}{report.combined_pips:+.0f}p{N}")
    print(f"  {'Sharpe ratio':<25} {report.combined_sharpe}")
    print(f"  {'Avg max drawdown':<25} {report.avg_max_drawdown}%")
    print(f"  {'Window consistency':<25} {con_c}{report.consistency}%{N} "
          f"({sum(1 for w in report.windows if w.test_result and w.test_result.total_pips > 0)}"
          f"/{len(report.windows)} windows profitable)")

    if "ROBUST" in report.verdict:
        vc = G
    elif "BORDERLINE" in report.verdict:
        vc = Y
    else:
        vc = R

    print(f"\n  {B}Verdict:{N} {vc}{report.verdict}{N}")
    print(f"\n  Report saved: backtesting/walk_forward_report.html\n")


def _save_html(report, symbol, timeframe, broker_name, balance):
    windows_data = []
    equity_all   = [balance]

    for w in report.windows:
        r = w.test_result
        if not r:
            continue
        windows_data.append({
            "id":    w.window_id,
            "label": f"{w.test_start.strftime('%b %y')}",
            "wr":    r.win_rate,
            "pf":    r.profit_factor,
            "pips":  r.total_pips,
            "dd":    r.max_drawdown,
            "trades":r.total_trades,
        })
        # chain equity curves
        if r.equity_curve:
            last = equity_all[-1]
            scale = last / r.equity_curve[0] if r.equity_curve[0] != 0 else 1
            equity_all.extend([round(v * scale, 2) for v in r.equity_curve[1:]])

    wdata_json  = json.dumps(windows_data)
    equity_json = json.dumps(equity_all)

    verdict_color = ("#00e676" if "ROBUST" in report.verdict
                     else "#ffab00" if "BORDERLINE" in report.verdict
                     else "#ff4444")

    html = f"""<!DOCTYPE html>
<html><head><meta charset="UTF-8">
<title>Walk-Forward Report — {symbol}</title>
<script src="https://cdnjs.cloudflare.com/ajax/libs/Chart.js/4.4.1/chart.umd.min.js"></script>
<style>
  *{{box-sizing:border-box;margin:0;padding:0}}
  body{{background:#0a0c0f;color:#c8d4e3;font-family:'Segoe UI',sans-serif;font-size:14px;padding:24px}}
  h1{{font-size:18px;color:#e0eaf5;margin-bottom:4px}}
  .sub{{color:#506070;font-size:12px;margin-bottom:24px}}
  .verdict{{background:#111418;border:1px solid {verdict_color};border-radius:6px;
    padding:16px 20px;margin-bottom:20px;color:{verdict_color};font-weight:600;font-size:15px}}
  .grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:12px;margin-bottom:20px}}
  .card{{background:#111418;border:1px solid #1e2329;border-radius:6px;
    padding:14px;border-left:3px solid var(--a,#40c4ff)}}
  .card-label{{font-size:10px;text-transform:uppercase;letter-spacing:.1em;color:#506070;margin-bottom:5px}}
  .card-value{{font-size:20px;font-weight:600;color:var(--a,#c8d4e3)}}
  .chart-box{{background:#111418;border:1px solid #1e2329;border-radius:6px;padding:18px;margin-bottom:16px}}
  .chart-title{{font-size:11px;text-transform:uppercase;letter-spacing:.1em;color:#506070;margin-bottom:12px}}
  table{{width:100%;border-collapse:collapse;font-size:12px}}
  th{{color:#506070;text-align:left;padding:8px 12px;border-bottom:1px solid #1e2329}}
  td{{padding:8px 12px;border-bottom:1px solid #111418}}
  tr:hover td{{background:rgba(255,255,255,.02)}}
  .pos{{color:#00e676}} .neg{{color:#ff4444}} .neu{{color:#ffab00}}
</style></head><body>
<h1>Walk-Forward Report — {symbol} {timeframe}</h1>
<div class="sub">{broker_name} | Starting balance ${balance:,.0f}</div>

<div class="verdict">{report.verdict}</div>

<div class="grid">
  <div class="card" style="--a:{'#00e676' if report.combined_pips>0 else '#ff4444'}">
    <div class="card-label">OOS Total Pips</div>
    <div class="card-value">{report.combined_pips:+.0f}</div>
  </div>
  <div class="card" style="--a:{'#00e676' if report.combined_win_rate>=55 else '#ffab00'}">
    <div class="card-label">OOS Win Rate</div>
    <div class="card-value">{report.combined_win_rate}%</div>
  </div>
  <div class="card" style="--a:{'#00e676' if report.combined_pf>=1.3 else '#ffab00'}">
    <div class="card-label">OOS Profit Factor</div>
    <div class="card-value">{report.combined_pf}</div>
  </div>
  <div class="card" style="--a:#b388ff">
    <div class="card-label">Sharpe Ratio</div>
    <div class="card-value">{report.combined_sharpe}</div>
  </div>
  <div class="card" style="--a:#ff4444">
    <div class="card-label">Avg Max DD</div>
    <div class="card-value">{report.avg_max_drawdown}%</div>
  </div>
  <div class="card" style="--a:{verdict_color}">
    <div class="card-label">Window Consistency</div>
    <div class="card-value">{report.consistency}%</div>
  </div>
</div>

<div class="chart-box">
  <div class="chart-title">Chained Out-of-Sample Equity Curve</div>
  <canvas id="equity" height="70"></canvas>
</div>

<div class="chart-box">
  <div class="chart-title">Per-Window Results</div>
  <canvas id="pips" height="55"></canvas>
</div>

<div class="chart-box">
  <div class="chart-title">Window Detail Table</div>
  <table><thead><tr>
    <th>#</th><th>Test Period</th><th>Trades</th>
    <th>Win Rate</th><th>Profit Factor</th><th>Pips</th><th>Max DD</th>
  </tr></thead><tbody id="tbody"></tbody></table>
</div>

<script>
const windows = {wdata_json};
const equity  = {equity_json};

const opts = {{
  responsive:true,
  plugins:{{legend:{{display:false}}}},
  scales:{{
    x:{{display:false}},
    y:{{grid:{{color:'#1e2329'}},ticks:{{color:'#506070',font:{{size:10}}}}}}
  }}
}};

new Chart(document.getElementById('equity'),{{
  type:'line', options:{{...opts,plugins:{{legend:{{display:false}}}}}},
  data:{{
    labels: equity.map((_,i)=>i),
    datasets:[{{data:equity,borderColor:'#40c4ff',borderWidth:1.5,
      fill:true,backgroundColor:'rgba(64,196,255,0.07)',pointRadius:0,tension:0.3}}]
  }}
}});

new Chart(document.getElementById('pips'),{{
  type:'bar',
  data:{{
    labels: windows.map(w=>w.label),
    datasets:[{{
      data: windows.map(w=>w.pips),
      backgroundColor: windows.map(w=>w.pips>0?'rgba(0,230,118,0.7)':'rgba(255,68,68,0.7)'),
      borderWidth:0, borderRadius:3,
    }}]
  }},
  options:{{...opts,
    scales:{{
      x:{{grid:{{color:'#1e2329'}},ticks:{{color:'#506070',font:{{size:10}}}}}},
      y:{{grid:{{color:'#1e2329'}},ticks:{{color:'#506070',font:{{size:10}}}}}}
    }}
  }}
}});

const tbody = document.getElementById('tbody');
windows.forEach(w=>{{
  const pc = w.pips>0?'pos':w.pips<0?'neg':'neu';
  const wrc= w.wr>=55?'pos':w.wr>=45?'neu':'neg';
  const pfc= w.pf>=1.3?'pos':w.pf>=1.0?'neu':'neg';
  tbody.innerHTML += `<tr>
    <td>${{w.id}}</td><td>${{w.label}}</td><td>${{w.trades}}</td>
    <td class="${{wrc}}">${{w.wr.toFixed(1)}}%</td>
    <td class="${{pfc}}">${{w.pf.toFixed(2)}}</td>
    <td class="${{pc}}">${{w.pips>0?'+':''}}${{w.pips.toFixed(0)}}p</td>
    <td>${{w.dd.toFixed(1)}}%</td>
  </tr>`;
}});
</script>
</body></html>"""

    os.makedirs("backtesting", exist_ok=True)
    with open("backtesting/walk_forward_report.html", "w") as f:
        f.write(html)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--symbol",  default="EURUSD")
    ap.add_argument("--tf",      default="M5")
    ap.add_argument("--months",  type=int, default=12)
    ap.add_argument("--train",   type=int, default=4)
    ap.add_argument("--test",    type=int, default=1)
    ap.add_argument("--step",    type=int, default=1)
    ap.add_argument("--broker",  default="ic_markets_raw",
                    choices=["ic_markets_raw","pepperstone_razor",
                             "standard_account","conservative"])
    ap.add_argument("--balance", type=float, default=10_000)
    args = ap.parse_args()
    run(symbol=args.symbol, timeframe=args.tf, total_months=args.months,
        train_months=args.train, test_months=args.test, step_months=args.step,
        broker_name=args.broker, balance=args.balance)
