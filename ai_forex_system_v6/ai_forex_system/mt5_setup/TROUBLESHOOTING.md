# MT5 + Wine Troubleshooting Guide

## Most Common Issues and Exact Fixes

---

### Problem 1: `mt5.initialize()` returns False

**Error:** `(-10004, 'Terminal is not found')`

**Cause:** MT5 terminal is not running, or Wine cannot find it.

**Fix:**
```bash
# Step 1 — Make sure Xvfb is running
Xvfb :99 -screen 0 1024x768x24 &

# Step 2 — Launch MT5
WINEPREFIX=~/.mt5 DISPLAY=:99 wine ~/.mt5/drive_c/Program\ Files/MetaTrader\ 5/terminal64.exe &

# Step 3 — Wait 10 seconds, then test
sleep 10
python mt5_setup/test_mt5_connection.py
```

---

### Problem 2: Wine install fails on Ubuntu 24.04

**Error:** `Package 'winehq-stable' has no installation candidate`

**Fix:**
```bash
# Use staging branch instead
sudo apt install --install-recommends winehq-staging
```

---

### Problem 3: MT5 installer hangs

**Cause:** No display available for the installer GUI.

**Fix:**
```bash
# Start virtual display first
Xvfb :99 -screen 0 1024x768x24 &
sleep 2

# Then run installer with display
DISPLAY=:99 WINEPREFIX=~/.mt5 wine ~/mt5setup.exe /auto
```

---

### Problem 4: Login fails — wrong server name

**Cause:** Broker server names are exact strings.

**Fix:**
- Open MT5 on Windows first (or ask your broker)
- Go to: File → Open Account → find your broker
- The server name looks like: `ICMarketsSC-Demo` or `Pepperstone-Edge-Live`
- Copy the EXACT string into your `.env` file:

```env
MT5_SERVER=ICMarketsSC-Demo
```

---

### Problem 5: `MetaTrader5` package import error

**Error:** `ImportError: No module named 'MetaTrader5'`

**Fix:**
```bash
source venv/bin/activate
pip install MetaTrader5

# If that fails on Linux:
pip install MetaTrader5 --index-url https://pypi.org/simple/
```

---

### Problem 6: MT5 Python API only works on Windows

**Reality check:** The official `MetaTrader5` Python package communicates
with the MT5 terminal via a local IPC socket. On Linux, you need MT5
running under Wine for this to work.

**Alternative if Wine is too complex — use OANDA or IG instead:**

```python
# oanda_connector.py alternative
import oandapyV20
from oandapyV20.endpoints import orders, pricing

client = oandapyV20.API(access_token="YOUR_TOKEN", environment="practice")
```

OANDA has a REST API that works natively on Linux with no Wine required.

---

### Problem 7: Symbols not found after login

**Cause:** Not all symbols are visible by default in MT5.

**Fix in MT5 terminal:**
1. Open MT5 (via Wine)
2. Right-click in Market Watch → Show All
3. Or: View → Symbols → find your pair → Show

**Fix in Python:**
```python
# Enable symbol before using it
mt5.symbol_select("EURUSD", True)
mt5.symbol_select("GBPUSD", True)
```

---

### Problem 8: Algo trading is blocked

**Error:** Orders fail with `10027` (autotrading disabled)

**Fix in MT5 terminal:**
1. Tools → Options → Expert Advisors
2. Check: "Allow algorithmic trading"
3. Also check the toolbar — the "Algo Trading" button must be green

---

### Problem 9: Running on a headless server (VPS)

```bash
# Install Xvfb
sudo apt install xvfb

# Create a systemd service for Xvfb
sudo tee /etc/systemd/system/xvfb.service << EOF
[Unit]
Description=Xvfb Virtual Display
After=network.target

[Service]
ExecStart=/usr/bin/Xvfb :99 -screen 0 1024x768x24
Restart=always
User=$USER

[Install]
WantedBy=multi-user.target
EOF

sudo systemctl enable xvfb
sudo systemctl start xvfb

# Create systemd service for MT5
sudo tee /etc/systemd/system/mt5.service << EOF
[Unit]
Description=MetaTrader5 via Wine
After=xvfb.service

[Service]
Environment=DISPLAY=:99
Environment=WINEPREFIX=/home/$USER/.mt5
ExecStart=/usr/bin/wine /home/$USER/.mt5/drive_c/Program\ Files/MetaTrader\ 5/terminal64.exe
Restart=on-failure
User=$USER

[Install]
WantedBy=multi-user.target
EOF

sudo systemctl enable mt5
sudo systemctl start mt5
```

---

### Problem 10: Alternative brokers that work well with MT5 on Linux

| Broker          | Demo Account | Server String Example          |
|-----------------|--------------|-------------------------------|
| IC Markets      | Yes (free)   | `ICMarketsSC-Demo`            |
| Pepperstone     | Yes (free)   | `Pepperstone-Edge-Demo`       |
| Exness          | Yes (free)   | `Exness-MT5Trial`             |
| FP Markets      | Yes (free)   | `FPMarkets-Demo`              |
| OANDA           | Yes (free)   | Use REST API instead (easier) |

**Recommendation:** Start with IC Markets or Pepperstone demo.
They are reliable, have tight spreads, and support the full MT5 Python API.

---

### Quick sanity check commands

```bash
# Is Wine installed?
wine --version

# Is Xvfb running?
pgrep -l Xvfb

# Is MT5 terminal running?
pgrep -l terminal64

# Where is terminal64.exe?
find ~/.mt5 -name "terminal64.exe"

# Full diagnostics
python mt5_setup/test_mt5_connection.py
```
