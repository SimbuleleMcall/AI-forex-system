"""
lstm/train_lstm.py
Trains the LSTM model and saves training history as an HTML chart.

Run:
  python -m lstm.train_lstm
  python -m lstm.train_lstm --epochs 100 --hidden 256 --layers 3
"""

import sys
import os
import argparse
import logging
import json

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)

G = "\033[92m"; R = "\033[91m"; Y = "\033[93m"; C = "\033[96m"; B = "\033[1m"; N = "\033[0m"


def run(epochs=50, hidden=128, layers=2, dropout=0.3, lr=1e-3, batch=32, seq_len=10):
    sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

    from config.settings import Settings
    from lstm.lstm_model import ForexLSTM

    settings = Settings()
    os.makedirs(settings.MODEL_DIR, exist_ok=True)

    print(f"\n{B}{'━'*52}")
    print(f"   LSTM Training — AI Forex Sentiment System")
    print(f"{'━'*52}{N}")
    print(f"  Hidden size:   {hidden}")
    print(f"  Layers:        {layers}")
    print(f"  Sequence len:  {seq_len}")
    print(f"  Epochs:        {epochs}")
    print(f"  Learning rate: {lr}")
    print(f"  Batch size:    {batch}\n")

    model = ForexLSTM(
        settings,
        hidden_size=hidden,
        num_layers=layers,
        dropout=dropout,
        sequence_len=seq_len,
    )

    history = model.train(epochs=epochs, batch_size=batch, lr=lr)

    if not history:
        print(f"\n  {R}Training failed — see logs above{N}")
        return

    # ── Print summary ──────────────────────────────────────────
    final_acc  = history["val_acc"][-1]   if history["val_acc"]   else 0
    best_acc   = max(history["val_acc"])  if history["val_acc"]   else 0
    final_loss = history["val_loss"][-1]  if history["val_loss"]  else 0
    acc_col    = G if best_acc > 0.60 else Y if best_acc > 0.45 else R

    print(f"\n{B}{'━'*52}")
    print(f"   Training Complete{N}")
    print(f"  Final val accuracy:  {acc_col}{final_acc:.1%}{N}")
    print(f"  Best  val accuracy:  {acc_col}{best_acc:.1%}{N}")
    print(f"  Final val loss:      {final_loss:.4f}")
    print(f"  Model saved:         {settings.MODEL_DIR}/lstm_v1.pt\n")

    _save_training_chart(history)
    print(f"  Training chart:      lstm/training_history.html\n")


def _save_training_chart(history):
    train_loss = json.dumps(history.get("train_loss", []))
    val_loss   = json.dumps(history.get("val_loss",   []))
    val_acc    = json.dumps(history.get("val_acc",    []))
    epochs     = len(history.get("train_loss", []))
    labels     = json.dumps(list(range(1, epochs + 1)))

    html = f"""<!DOCTYPE html>
<html><head><meta charset="UTF-8">
<title>LSTM Training History</title>
<script src="https://cdnjs.cloudflare.com/ajax/libs/Chart.js/4.4.1/chart.umd.min.js"></script>
<style>
  *{{box-sizing:border-box;margin:0;padding:0}}
  body{{background:#0a0c0f;color:#c8d4e3;font-family:'Segoe UI',sans-serif;padding:24px}}
  h1{{font-size:18px;color:#e0eaf5;margin-bottom:4px}}
  .sub{{color:#506070;font-size:12px;margin-bottom:24px}}
  .chart-box{{background:#111418;border:1px solid #1e2329;border-radius:6px;padding:18px;margin-bottom:16px}}
  .chart-title{{font-size:11px;text-transform:uppercase;letter-spacing:.1em;color:#506070;margin-bottom:14px}}
</style>
</head><body>
<h1>LSTM Training History</h1>
<div class="sub">Forex Sentiment Sequence Model</div>

<div class="chart-box">
  <div class="chart-title">Loss (Train vs Validation)</div>
  <canvas id="loss" height="60"></canvas>
</div>

<div class="chart-box">
  <div class="chart-title">Validation Accuracy</div>
  <canvas id="acc" height="60"></canvas>
</div>

<script>
const labels = {labels};
const opts = {{
  responsive:true,
  plugins:{{legend:{{labels:{{color:'#8899aa',font:{{size:11}}}}}}}},
  scales:{{
    x:{{grid:{{color:'#1e2329'}},ticks:{{color:'#506070',font:{{size:10}}}}}},
    y:{{grid:{{color:'#1e2329'}},ticks:{{color:'#506070',font:{{size:10}}}}}}
  }}
}};

new Chart(document.getElementById('loss'),{{
  type:'line', options:opts,
  data:{{labels,datasets:[
    {{label:'Train Loss',data:{train_loss},borderColor:'#40c4ff',borderWidth:1.5,pointRadius:0,tension:0.3}},
    {{label:'Val Loss',  data:{val_loss},  borderColor:'#ff4444',borderWidth:1.5,pointRadius:0,tension:0.3}},
  ]}}
}});

new Chart(document.getElementById('acc'),{{
  type:'line', options:opts,
  data:{{labels,datasets:[
    {{label:'Val Accuracy',data:{val_acc},borderColor:'#00e676',
      borderWidth:1.5,pointRadius:0,tension:0.3,
      fill:true,backgroundColor:'rgba(0,230,118,0.06)'}}
  ]}}
}});
</script>
</body></html>"""

    os.makedirs("lstm", exist_ok=True)
    with open("lstm/training_history.html", "w") as f:
        f.write(html)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--epochs",  type=int,   default=50)
    ap.add_argument("--hidden",  type=int,   default=128)
    ap.add_argument("--layers",  type=int,   default=2)
    ap.add_argument("--dropout", type=float, default=0.3)
    ap.add_argument("--lr",      type=float, default=1e-3)
    ap.add_argument("--batch",   type=int,   default=32)
    ap.add_argument("--seq-len", type=int,   default=10)
    args = ap.parse_args()
    run(epochs=args.epochs, hidden=args.hidden, layers=args.layers,
        dropout=args.dropout, lr=args.lr, batch=args.batch, seq_len=args.seq_len)
