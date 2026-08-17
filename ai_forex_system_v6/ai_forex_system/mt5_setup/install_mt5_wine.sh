#!/usr/bin/env bash
# =============================================================================
# mt5_setup/install_mt5_wine.sh
# Installs MetaTrader5 on Ubuntu/Linux via Wine.
# Tested on Ubuntu 22.04 LTS and 24.04 LTS.
#
# Run: bash mt5_setup/install_mt5_wine.sh
# =============================================================================

set -e

# ── Colors ────────────────────────────────────────────────────
RED='\033[0;31m'; GREEN='\033[0;32m'; YELLOW='\033[1;33m'
BLUE='\033[0;34m'; CYAN='\033[0;36m'; NC='\033[0m'

log()  { echo -e "${GREEN}[MT5]${NC} $1"; }
warn() { echo -e "${YELLOW}[WARN]${NC} $1"; }
err()  { echo -e "${RED}[ERROR]${NC} $1"; exit 1; }
info() { echo -e "${CYAN}[INFO]${NC} $1"; }

echo ""
echo -e "${BLUE}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${NC}"
echo -e "${BLUE}   MetaTrader5 + Wine Setup for Ubuntu/Linux     ${NC}"
echo -e "${BLUE}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${NC}"
echo ""

# ── Step 1: Architecture support ─────────────────────────────
log "Step 1/8: Enabling 32-bit architecture..."
sudo dpkg --add-architecture i386
sudo apt update -qq

# ── Step 2: Wine repository ───────────────────────────────────
log "Step 2/8: Adding Wine repository..."
sudo apt install -y wget software-properties-common apt-transport-https

wget -qO- https://dl.winehq.org/wine-builds/winehq.key | \
    sudo gpg --dearmor -o /usr/share/keyrings/winehq-archive.key

# Detect Ubuntu version
UBUNTU_VERSION=$(lsb_release -sc)
echo "deb [arch=amd64,i386 signed-by=/usr/share/keyrings/winehq-archive.key] \
https://dl.winehq.org/wine-builds/ubuntu/ ${UBUNTU_VERSION} main" | \
    sudo tee /etc/apt/sources.list.d/winehq.list

sudo apt update -qq

# ── Step 3: Install Wine ──────────────────────────────────────
log "Step 3/8: Installing Wine Stable..."
sudo apt install -y --install-recommends winehq-stable

wine --version && log "Wine installed: $(wine --version)"

# ── Step 4: Winetricks + dependencies ────────────────────────
log "Step 4/8: Installing Winetricks..."
sudo apt install -y winetricks xvfb cabextract

# Configure Wine prefix for MT5
export WINEPREFIX="$HOME/.mt5"
export WINEARCH=win64

log "Initializing Wine prefix at $WINEPREFIX ..."
DISPLAY=:99 Xvfb :99 -screen 0 1024x768x24 &
XVFB_PID=$!
sleep 2

DISPLAY=:99 winecfg /v win10 2>/dev/null || true
sleep 1

# ── Step 5: Visual C++ Runtime (required by MT5) ─────────────
log "Step 5/8: Installing Visual C++ redistributables..."
DISPLAY=:99 WINEPREFIX="$HOME/.mt5" winetricks -q vcrun2019 2>/dev/null || \
    warn "vcrun2019 install may have warnings — continuing..."

# ── Step 6: Download MT5 installer ───────────────────────────
log "Step 6/8: Downloading MetaTrader 5 installer..."
MT5_INSTALLER="$HOME/mt5setup.exe"

if [ ! -f "$MT5_INSTALLER" ]; then
    wget -q --show-progress \
        "https://download.mql5.com/cdn/web/metaquotes.software.corp/mt5/mt5setup.exe" \
        -O "$MT5_INSTALLER"
    log "MT5 installer downloaded"
else
    log "MT5 installer already exists — skipping download"
fi

# ── Step 7: Run installer ─────────────────────────────────────
log "Step 7/8: Installing MetaTrader5..."
info "The MT5 installer will open in a virtual display."
info "It installs silently — this takes 2-3 minutes."

DISPLAY=:99 WINEPREFIX="$HOME/.mt5" wine "$MT5_INSTALLER" /auto 2>/dev/null &
MT5_INSTALL_PID=$!

# Wait for installation
for i in $(seq 1 60); do
    if find "$HOME/.mt5" -name "terminal64.exe" 2>/dev/null | grep -q terminal64; then
        log "MT5 terminal found!"
        break
    fi
    echo -n "."
    sleep 3
done
echo ""

kill $MT5_INSTALL_PID 2>/dev/null || true
kill $XVFB_PID        2>/dev/null || true

MT5_EXE=$(find "$HOME/.mt5" -name "terminal64.exe" 2>/dev/null | head -1)
if [ -z "$MT5_EXE" ]; then
    warn "terminal64.exe not found in expected location."
    warn "Try running MT5 setup manually:"
    warn "  WINEPREFIX=~/.mt5 DISPLAY=:0 wine ~/mt5setup.exe"
else
    log "MT5 installed at: $MT5_EXE"
fi

# ── Step 8: Python MT5 bridge ────────────────────────────────
log "Step 8/8: Installing Python MetaTrader5 package..."
pip install MetaTrader5 --quiet

# ── Write launcher script ─────────────────────────────────────
cat > "$HOME/launch_mt5.sh" << 'LAUNCHER'
#!/usr/bin/env bash
# Launch MT5 in background (headless via Xvfb)
export WINEPREFIX="$HOME/.mt5"
export DISPLAY=:99

# Start virtual display if not running
if ! pgrep -x Xvfb > /dev/null; then
    Xvfb :99 -screen 0 1024x768x24 &
    sleep 1
fi

MT5_EXE=$(find "$HOME/.mt5" -name "terminal64.exe" | head -1)
if [ -n "$MT5_EXE" ]; then
    wine "$MT5_EXE" &
    echo "MT5 launched (PID: $!)"
else
    echo "ERROR: terminal64.exe not found in $WINEPREFIX"
fi
LAUNCHER

chmod +x "$HOME/launch_mt5.sh"

echo ""
echo -e "${GREEN}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${NC}"
echo -e "${GREEN}   MT5 Setup Complete!${NC}"
echo -e "${GREEN}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${NC}"
echo ""
echo "  Launch MT5:       bash ~/launch_mt5.sh"
echo "  Wine prefix:      ~/.mt5"
echo "  MT5 data folder:  ~/.mt5/drive_c/users/$USER/AppData/Roaming/MetaQuotes/"
echo ""
echo "  Next steps:"
echo "  1. bash ~/launch_mt5.sh"
echo "  2. Log in to your broker account inside MT5"
echo "  3. Enable: Tools → Options → Expert Advisors → Allow algorithmic trading"
echo "  4. Update .env with MT5_LOGIN, MT5_PASSWORD, MT5_SERVER"
echo "  5. python mt5_setup/test_mt5_connection.py"
echo ""
