"""
mt5_setup/test_mt5_connection.py
Tests the full MT5 connection pipeline and prints a diagnostic report.
Run: python mt5_setup/test_mt5_connection.py
"""

import os
import sys
import time
import subprocess
from datetime import datetime, timezone
from dotenv import load_dotenv

load_dotenv()

# ── Colors ────────────────────────────────────────────────────
GREEN  = "\033[92m"
RED    = "\033[91m"
YELLOW = "\033[93m"
CYAN   = "\033[96m"
BOLD   = "\033[1m"
RESET  = "\033[0m"

def ok(msg):  print(f"  {GREEN}✓{RESET}  {msg}")
def fail(msg):print(f"  {RED}✗{RESET}  {msg}")
def warn(msg):print(f"  {YELLOW}⚠{RESET}  {msg}")
def info(msg):print(f"  {CYAN}→{RESET}  {msg}")
def section(title):
    print(f"\n{BOLD}{title}{RESET}")
    print("  " + "─" * 50)


def run_diagnostics():
    print(f"\n{BOLD}{'━'*54}")
    print("   MT5 Connection Diagnostics")
    print(f"{'━'*54}{RESET}\n")

    results = {}

    # ── 1. Wine check ──────────────────────────────────────────
    section("1. Wine Environment")
    try:
        r = subprocess.run(["wine", "--version"], capture_output=True, text=True, timeout=5)
        ok(f"Wine found: {r.stdout.strip()}")
        results["wine"] = True
    except FileNotFoundError:
        fail("Wine not found — run: bash mt5_setup/install_mt5_wine.sh")
        results["wine"] = False
    except Exception as e:
        fail(f"Wine check failed: {e}")
        results["wine"] = False

    # ── 2. WINEPREFIX check ───────────────────────────────────
    section("2. MT5 Wine Prefix")
    wineprefix = os.path.expanduser("~/.mt5")
    if os.path.isdir(wineprefix):
        ok(f"Wine prefix exists: {wineprefix}")
        results["prefix"] = True
    else:
        fail(f"Wine prefix not found at {wineprefix}")
        results["prefix"] = False

    # ── 3. terminal64.exe check ───────────────────────────────
    section("3. MT5 Terminal")
    mt5_exe = None
    for root, dirs, files in os.walk(wineprefix):
        if "terminal64.exe" in files:
            mt5_exe = os.path.join(root, "terminal64.exe")
            break

    if mt5_exe:
        ok(f"terminal64.exe found:\n     {mt5_exe}")
        results["terminal"] = True
    else:
        fail("terminal64.exe not found — MT5 may not be installed")
        results["terminal"] = False

    # ── 4. Xvfb check ────────────────────────────────────────
    section("4. Virtual Display (Xvfb)")
    try:
        r = subprocess.run(["pgrep", "-x", "Xvfb"], capture_output=True)
        if r.returncode == 0:
            ok("Xvfb is running")
            results["xvfb"] = True
        else:
            warn("Xvfb not running — starting it now...")
            subprocess.Popen(["Xvfb", ":99", "-screen", "0", "1024x768x24"])
            time.sleep(1)
            ok("Xvfb started")
            results["xvfb"] = True
    except Exception as e:
        fail(f"Xvfb check failed: {e}")
        results["xvfb"] = False

    # ── 5. Python MetaTrader5 package ─────────────────────────
    section("5. Python MetaTrader5 Package")
    try:
        import MetaTrader5 as mt5
        ok(f"MetaTrader5 package imported (version: {mt5.__version__})")
        results["package"] = True
    except ImportError:
        fail("MetaTrader5 package not installed")
        info("Fix: pip install MetaTrader5")
        results["package"] = False
        _print_summary(results)
        return

    # ── 6. MT5 initialize ─────────────────────────────────────
    section("6. MT5 Initialize")
    try:
        init_ok = mt5.initialize()
        if init_ok:
            ok("mt5.initialize() succeeded")
            results["init"] = True
        else:
            err_code = mt5.last_error()
            fail(f"mt5.initialize() failed: {err_code}")
            info("Make sure MT5 terminal is running: bash ~/launch_mt5.sh")
            results["init"] = False
            _print_summary(results)
            return
    except Exception as e:
        fail(f"Initialize exception: {e}")
        results["init"] = False
        _print_summary(results)
        return

    # ── 7. Account login ──────────────────────────────────────
    section("7. Account Login")
    login    = int(os.getenv("MT5_LOGIN",    "0"))
    password = os.getenv("MT5_PASSWORD", "")
    server   = os.getenv("MT5_SERVER",   "")

    if not login:
        warn("MT5_LOGIN not set in .env — testing with demo/existing session")
    else:
        login_ok = mt5.login(login, password=password, server=server)
        if login_ok:
            ok(f"Logged in as account #{login}")
            results["login"] = True
        else:
            fail(f"Login failed: {mt5.last_error()}")
            results["login"] = False

    # ── 8. Account info ───────────────────────────────────────
    section("8. Account Information")
    account = mt5.account_info()
    if account:
        ok(f"Account: #{account.login}")
        ok(f"Name:     {account.name}")
        ok(f"Server:   {account.server}")
        ok(f"Balance:  {account.balance:.2f} {account.currency}")
        ok(f"Leverage: 1:{account.leverage}")
        ok(f"Type:     {'Demo' if account.trade_mode == 0 else 'Real'}")
        results["account"] = True
    else:
        fail(f"Could not get account info: {mt5.last_error()}")
        results["account"] = False

    # ── 9. Symbol test ────────────────────────────────────────
    section("9. Symbol Data Test")
    test_symbols = ["EURUSD", "GBPUSD", "USDJPY"]
    for sym in test_symbols:
        info_sym = mt5.symbol_info(sym)
        if info_sym:
            tick = mt5.symbol_info_tick(sym)
            if tick:
                spread = round((tick.ask - tick.bid) / info_sym.point)
                ok(f"{sym}: bid={tick.bid:.5f} ask={tick.ask:.5f} spread={spread}pts")
            else:
                ok(f"{sym}: symbol found (no live tick)")
        else:
            warn(f"{sym}: symbol not found on this broker")

    # ── 10. Historical data test ──────────────────────────────
    section("10. Historical Candle Data Test")
    import numpy as np
    rates = mt5.copy_rates_from_pos("EURUSD", mt5.TIMEFRAME_H1, 0, 10)
    if rates is not None and len(rates) > 0:
        ok(f"Retrieved {len(rates)} H1 candles for EURUSD")
        latest = rates[-1]
        t = datetime.fromtimestamp(latest["time"], tz=timezone.utc)
        ok(f"Latest candle: {t.strftime('%Y-%m-%d %H:%M')} UTC  "
           f"O:{latest['open']:.5f} H:{latest['high']:.5f} "
           f"L:{latest['low']:.5f} C:{latest['close']:.5f}")
        results["data"] = True
    else:
        fail(f"Could not retrieve candle data: {mt5.last_error()}")
        results["data"] = False

    mt5.shutdown()
    ok("MT5 disconnected cleanly")

    _print_summary(results)


def _print_summary(results):
    passed = sum(1 for v in results.values() if v)
    total  = len(results)
    color  = GREEN if passed == total else (YELLOW if passed >= total//2 else RED)

    print(f"\n{BOLD}{'━'*54}")
    print(f"   Diagnostic Summary: {color}{passed}/{total} checks passed{RESET}{BOLD}")
    print(f"{'━'*54}{RESET}\n")

    for check, status in results.items():
        icon = f"{GREEN}✓" if status else f"{RED}✗"
        print(f"  {icon}{RESET}  {check}")

    if passed == total:
        print(f"\n  {GREEN}{BOLD}✓ MT5 fully operational — ready for live trading!{RESET}")
    else:
        failed = [k for k, v in results.items() if not v]
        print(f"\n  {YELLOW}Fix required for: {', '.join(failed)}{RESET}")
        print(f"  {CYAN}See mt5_setup/TROUBLESHOOTING.md for solutions{RESET}")
    print()


if __name__ == "__main__":
    run_diagnostics()
