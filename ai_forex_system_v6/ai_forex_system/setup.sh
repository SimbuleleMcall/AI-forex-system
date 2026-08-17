#!/usr/bin/env bash
# setup.sh — One-shot environment setup for AI Forex System on Ubuntu/Linux
# Run: bash setup.sh

set -e
echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
echo "  AI Forex Intelligence System Setup"
echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"

# ── System packages ───────────────────────────────────────────
echo "[1/7] Installing system packages..."
sudo apt update -qq
sudo apt install -y python3 python3-pip python3-venv \
    postgresql postgresql-contrib libpq-dev \
    build-essential wget curl git

# ── TA-Lib C library ──────────────────────────────────────────
echo "[2/7] Installing TA-Lib C library..."
if ! dpkg -l | grep -q libta-lib; then
    wget -q https://github.com/TA-Lib/ta-lib/releases/download/v0.4.0/ta-lib-0.4.0-src.tar.gz
    tar -xzf ta-lib-0.4.0-src.tar.gz
    cd ta-lib && ./configure --prefix=/usr && make -j$(nproc) && sudo make install && cd ..
    rm -rf ta-lib ta-lib-0.4.0-src.tar.gz
fi

# ── Python venv ───────────────────────────────────────────────
echo "[3/7] Creating Python virtual environment..."
python3 -m venv venv
source venv/bin/activate

pip install --upgrade pip -q
pip install -r requirements.txt -q

# ── PostgreSQL setup ──────────────────────────────────────────
echo "[4/7] Setting up PostgreSQL..."
sudo systemctl start postgresql
sudo -u postgres psql -c "CREATE USER forex_user WITH PASSWORD 'forex_pass';" 2>/dev/null || true
sudo -u postgres psql -c "CREATE DATABASE ai_forex OWNER forex_user;" 2>/dev/null || true
sudo -u postgres psql -c "GRANT ALL PRIVILEGES ON DATABASE ai_forex TO forex_user;" 2>/dev/null || true

# ── .env file ─────────────────────────────────────────────────
echo "[5/7] Creating .env template..."
if [ ! -f .env ]; then
cat > .env << 'EOF'
# Database
DATABASE_URL=postgresql://forex_user:forex_pass@localhost:5432/ai_forex

# MT5 credentials (fill in your broker details)
MT5_LOGIN=0
MT5_PASSWORD=
MT5_SERVER=

# News APIs
NEWS_API_KEY=

# Safety
LIVE_TRADING=false

# Logging
LOG_LEVEL=INFO
EOF
fi

# ── Directory structure ────────────────────────────────────────
echo "[6/7] Creating directories..."
mkdir -p logs models data notebooks

# ── __init__.py files ─────────────────────────────────────────
echo "[7/7] Creating package init files..."
for dir in config database news_collector market_data sentiment_engine \
           correlation features prediction decision execution dashboard tests; do
    touch "${dir}/__init__.py"
done

echo ""
echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
echo "  Setup complete!"
echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
echo ""
echo "  Next steps:"
echo "  1. Edit .env with your API keys"
echo "  2. source venv/bin/activate"
echo "  3. python main.py --mode collect"
echo "  4. uvicorn dashboard.app:app --port 8080"
echo ""
