#!/usr/bin/env bash
# =============================================================================
# scheduler/install_scheduler.sh
# Installs the AI Forex scheduler as a systemd service that:
#   - starts automatically on boot
#   - restarts itself if it crashes
#   - runs permanently in the background
#
# Run: bash scheduler/install_scheduler.sh
# =============================================================================

set -e

GREEN='\033[0;32m'; YELLOW='\033[1;33m'; CYAN='\033[0;36m'; NC='\033[0m'
log()  { echo -e "${GREEN}[INSTALL]${NC} $1"; }
warn() { echo -e "${YELLOW}[WARN]${NC} $1"; }
info() { echo -e "${CYAN}[INFO]${NC} $1"; }

# ── Detect project root ───────────────────────────────────────
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(dirname "$SCRIPT_DIR")"
USERNAME="$(whoami)"
PYTHON="$PROJECT_DIR/venv/bin/python"

# Fall back to system Python if venv doesn't exist
if [ ! -f "$PYTHON" ]; then
    PYTHON="$(which python3)"
    warn "venv not found — using system Python: $PYTHON"
fi

log "Project directory : $PROJECT_DIR"
log "Running as user   : $USERNAME"
log "Python            : $PYTHON"

# ── Sanity checks ─────────────────────────────────────────────
if [ ! -f "$PROJECT_DIR/.env" ]; then
    warn ".env file not found at $PROJECT_DIR/.env"
    warn "Create it first: cp .env.example .env && nano .env"
fi

if ! systemctl is-active --quiet postgresql 2>/dev/null; then
    warn "PostgreSQL does not appear to be running"
    warn "Start it: sudo systemctl start postgresql"
fi

# ── Create log directory ──────────────────────────────────────
mkdir -p "$PROJECT_DIR/logs"

# ── Write systemd service file ────────────────────────────────
SERVICE_FILE="/etc/systemd/system/ai_forex.service"
log "Writing service file: $SERVICE_FILE"

sudo tee "$SERVICE_FILE" > /dev/null << EOF
[Unit]
Description=AI Forex Data Collection Scheduler
After=network-online.target postgresql.service
Wants=network-online.target

[Service]
User=$USERNAME
WorkingDirectory=$PROJECT_DIR
ExecStart=$PYTHON -m scheduler.run_scheduler
EnvironmentFile=$PROJECT_DIR/.env
Restart=always
RestartSec=30
StartLimitInterval=300
StartLimitBurst=5
StandardOutput=append:$PROJECT_DIR/logs/systemd.log
StandardError=append:$PROJECT_DIR/logs/systemd.log
TimeoutStartSec=60
TimeoutStopSec=30

[Install]
WantedBy=multi-user.target
EOF

# ── Enable and start ──────────────────────────────────────────
log "Reloading systemd daemon..."
sudo systemctl daemon-reload

log "Enabling service (auto-start on boot)..."
sudo systemctl enable ai_forex

log "Starting service..."
sudo systemctl start ai_forex

# ── Wait and verify ───────────────────────────────────────────
sleep 3

if systemctl is-active --quiet ai_forex; then
    log "Service is running!"
else
    warn "Service may not have started. Check logs:"
    warn "  sudo journalctl -u ai_forex -n 50"
    warn "  tail -f $PROJECT_DIR/logs/scheduler.log"
fi

# ── Print status ──────────────────────────────────────────────
echo ""
echo -e "${GREEN}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${NC}"
echo -e "${GREEN}  Scheduler installed and running!${NC}"
echo -e "${GREEN}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${NC}"
echo ""
echo "  Useful commands:"
echo ""
echo "  Check status      sudo systemctl status ai_forex"
echo "  View live logs    tail -f $PROJECT_DIR/logs/scheduler.log"
echo "  View systemd log  sudo journalctl -u ai_forex -f"
echo "  Stop scheduler    sudo systemctl stop ai_forex"
echo "  Start scheduler   sudo systemctl start ai_forex"
echo "  Restart           sudo systemctl restart ai_forex"
echo "  Disable autostart sudo systemctl disable ai_forex"
echo ""
echo "  Run one job now   python -m scheduler.run_scheduler --run-now collect_calendar"
echo "  See all jobs      python -m scheduler.run_scheduler --dry-run"
echo ""
echo "  Daily summary     tail -f $PROJECT_DIR/logs/daily_summary.log"
echo "  Health log        tail -f $PROJECT_DIR/logs/health.log"
echo ""
