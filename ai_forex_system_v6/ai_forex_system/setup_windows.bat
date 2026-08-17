@echo off
REM ============================================================
REM setup_windows.bat
REM One-shot Windows setup for AI Forex Intelligence System
REM
REM Run as Administrator:
REM   Right-click setup_windows.bat → Run as administrator
REM ============================================================

setlocal EnableDelayedExpansion
title AI Forex System — Windows Setup
color 0A

echo.
echo  ================================================
echo   AI Forex Intelligence System — Windows Setup
echo  ================================================
echo.

REM ── Check administrator ──────────────────────────────────
net session >nul 2>&1
if %errorLevel% neq 0 (
    echo  [ERROR] Please run as Administrator
    echo  Right-click this file and select "Run as administrator"
    pause
    exit /b 1
)

REM ── Check Python ─────────────────────────────────────────
echo  [1/7] Checking Python...
python --version >nul 2>&1
if %errorLevel% neq 0 (
    echo  [ERROR] Python not found.
    echo  Download from: https://www.python.org/downloads/
    echo  IMPORTANT: Check "Add Python to PATH" during install
    pause
    exit /b 1
)
for /f "tokens=*" %%i in ('python --version') do echo  Found: %%i

REM ── Check pip ────────────────────────────────────────────
echo  [2/7] Upgrading pip...
python -m pip install --upgrade pip --quiet

REM ── Install PostgreSQL check ──────────────────────────────
echo  [3/7] Checking PostgreSQL...
psql --version >nul 2>&1
if %errorLevel% neq 0 (
    echo.
    echo  [!] PostgreSQL not found.
    echo  Download from: https://www.postgresql.org/download/windows/
    echo  During install:
    echo    - Remember the password you set for 'postgres' user
    echo    - Default port 5432 is fine
    echo    - Install pgAdmin (optional but helpful)
    echo.
    echo  After installing PostgreSQL, run this script again.
    pause
    exit /b 1
)
for /f "tokens=*" %%i in ('psql --version') do echo  Found: %%i

REM ── Create virtual environment ────────────────────────────
echo  [4/7] Creating Python virtual environment...
if not exist "venv\" (
    python -m venv venv
    echo  Virtual environment created
) else (
    echo  Virtual environment already exists
)

REM ── Install Python packages ───────────────────────────────
echo  [5/7] Installing Python packages (this takes a few minutes)...
call venv\Scripts\activate.bat

pip install pandas numpy scikit-learn --quiet
pip install torch --index-url https://download.pytorch.org/whl/cpu --quiet
pip install transformers vaderSentiment --quiet
pip install xgboost --quiet
pip install psycopg2-binary --quiet
pip install requests beautifulsoup4 --quiet
pip install fastapi uvicorn --quiet
pip install python-dotenv colorama --quiet
pip install MetaTrader5 --quiet
pip install plotly --quiet

echo  Packages installed

REM ── Create PostgreSQL database ────────────────────────────
echo  [6/7] Setting up database...
echo  Creating database ai_forex and user forex_user...

psql -U postgres -c "CREATE USER forex_user WITH PASSWORD 'forex_pass';" 2>nul
psql -U postgres -c "CREATE DATABASE ai_forex OWNER forex_user;" 2>nul
psql -U postgres -c "GRANT ALL PRIVILEGES ON DATABASE ai_forex TO forex_user;" 2>nul
echo  Database ready (ignore errors if already exists)

REM ── Create .env file ──────────────────────────────────────
echo  [7/7] Creating configuration file...
if not exist ".env" (
    (
        echo DATABASE_URL=postgresql://forex_user:forex_pass@localhost:5432/ai_forex
        echo MT5_LOGIN=0
        echo MT5_PASSWORD=
        echo MT5_SERVER=
        echo NEWS_API_KEY=
        echo LIVE_TRADING=false
        echo LOG_LEVEL=INFO
        echo FINBERT_BATCH_SIZE=4
        echo LSTM_HIDDEN_SIZE=64
    ) > .env
    echo  .env created
) else (
    echo  .env already exists — skipping
)

REM ── Create directories ────────────────────────────────────
if not exist "logs\"        mkdir logs
if not exist "models\"      mkdir models
if not exist "checkpoints\" mkdir checkpoints
if not exist "data\"        mkdir data

REM ── Create __init__.py files ──────────────────────────────
for %%d in (config database news_collector market_data sentiment_engine
            correlation features prediction decision execution dashboard
            tests scheduler lstm backtesting monitor utils checkpoints) do (
    if not exist "%%d\__init__.py" (
        type nul > "%%d\__init__.py"
    )
)

REM ── Install Windows Task Scheduler ───────────────────────
echo.
echo  Installing Windows Task Scheduler (auto-start on boot)...
python scheduler\install_windows_task.py
if %errorLevel% equ 0 (
    echo  Task Scheduler installed successfully
) else (
    echo  [!] Task Scheduler install failed — run manually later
)

REM ── Done ──────────────────────────────────────────────────
echo.
echo  ================================================
echo   Setup Complete!
echo  ================================================
echo.
echo  Next steps:
echo.
echo  1. Edit .env with your API keys:
echo     notepad .env
echo.
echo  2. Add your News API key (free):
echo     https://newsapi.org/register
echo.
echo  3. Start collecting data:
echo     venv\Scripts\activate
echo     python main.py --mode collect
echo.
echo  4. Check scheduler status:
echo     python -m scheduler.health_check
echo.
echo  5. View dashboard:
echo     python main.py --mode dashboard
echo     Then open: http://localhost:8080
echo.
echo  MT5 on Windows:
echo     - MT5 is native on Windows — no Wine needed!
echo     - Download from your broker's website
echo     - Fill MT5_LOGIN, MT5_PASSWORD, MT5_SERVER in .env
echo     - Run: python mt5_setup\test_mt5_connection.py
echo.
pause
