"""
utils/platform.py
Cross-platform utilities — makes the entire system work on both
Windows and Linux without changing any other code.

Handles:
  - Path separators (Windows uses \\ Linux uses /)
  - Signal handling (Windows doesn't have SIGTERM)
  - Process management (Windows PID files work differently)
  - File locking (different APIs on Windows vs Linux)
  - Terminal colors (Windows needs colorama)
  - systemd vs Windows Task Scheduler detection
"""

import os
import sys
import platform
import logging
from pathlib import Path

logger = logging.getLogger(__name__)

# ── OS detection ──────────────────────────────────────────────
IS_WINDOWS = platform.system() == "Windows"
IS_LINUX   = platform.system() == "Linux"
IS_MAC     = platform.system() == "Darwin"

OS_NAME = platform.system()
logger.debug(f"Platform: {OS_NAME} | Python {sys.version.split()[0]}")


# ── Color support ──────────────────────────────────────────────
def setup_colors():
    """Enable ANSI colors on Windows via colorama."""
    if IS_WINDOWS:
        try:
            import colorama
            colorama.init(autoreset=True)
        except ImportError:
            # colorama not installed — disable colors
            pass

setup_colors()


# ── Path utilities ────────────────────────────────────────────

def project_root() -> Path:
    """Absolute path to the project root directory."""
    return Path(__file__).parent.parent.resolve()

def data_dir() -> Path:
    p = project_root() / "data"
    p.mkdir(exist_ok=True)
    return p

def logs_dir() -> Path:
    p = project_root() / "logs"
    p.mkdir(exist_ok=True)
    return p

def models_dir() -> Path:
    p = project_root() / "models"
    p.mkdir(exist_ok=True)
    return p

def checkpoints_dir() -> Path:
    p = project_root() / "checkpoints"
    p.mkdir(exist_ok=True)
    return p

def path(*parts) -> Path:
    """Build a cross-platform path from parts."""
    return project_root().joinpath(*parts)


# ── Signal handling ───────────────────────────────────────────

def register_shutdown_handler(handler_fn):
    """
    Register a shutdown handler that works on both Windows and Linux.

    On Linux: handles SIGINT + SIGTERM
    On Windows: handles SIGINT + SIGBREAK (Ctrl+C and Ctrl+Break)
    """
    import signal

    signal.signal(signal.SIGINT, handler_fn)

    if IS_LINUX or IS_MAC:
        signal.signal(signal.SIGTERM, handler_fn)
    elif IS_WINDOWS:
        try:
            signal.signal(signal.SIGBREAK, handler_fn)
        except AttributeError:
            pass   # SIGBREAK not always available


# ── PID file management ───────────────────────────────────────

class PidFile:
    """Cross-platform PID file for tracking running processes."""

    def __init__(self, name: str = "scheduler"):
        self.path = logs_dir() / f"{name}.pid"

    def write(self):
        self.path.write_text(str(os.getpid()))

    def read(self) -> int:
        try:
            return int(self.path.read_text().strip())
        except Exception:
            return 0

    def is_running(self) -> bool:
        pid = self.read()
        if pid == 0:
            return False
        try:
            if IS_WINDOWS:
                import ctypes
                handle = ctypes.windll.kernel32.OpenProcess(0x0400, False, pid)
                if handle:
                    ctypes.windll.kernel32.CloseHandle(handle)
                    return True
                return False
            else:
                os.kill(pid, 0)
                return True
        except (ProcessLookupError, PermissionError, OSError):
            return False

    def delete(self):
        try:
            self.path.unlink()
        except FileNotFoundError:
            pass


# ── Terminal utilities ────────────────────────────────────────

def clear_screen():
    os.system("cls" if IS_WINDOWS else "clear")


def pause_signal():
    """
    Block main thread waiting for signal.
    Works on Linux (signal.pause) and Windows (sleep loop).
    """
    import time
    import signal
    if IS_LINUX or IS_MAC:
        try:
            signal.pause()
        except AttributeError:
            while True:
                time.sleep(60)
    else:
        while True:
            time.sleep(60)


# ── Windows-specific MT5 path detection ──────────────────────

def find_mt5_windows() -> str:
    """Find MetaTrader5 terminal64.exe on Windows."""
    if not IS_WINDOWS:
        return ""

    common_paths = [
        r"C:\Program Files\MetaTrader 5\terminal64.exe",
        r"C:\Program Files (x86)\MetaTrader 5\terminal64.exe",
        os.path.expandvars(r"%APPDATA%\MetaQuotes\Terminal"),
    ]

    for p in common_paths:
        if os.path.exists(p):
            return p

    # Search APPDATA for MetaQuotes installations
    appdata = os.environ.get("APPDATA", "")
    mq_path = os.path.join(appdata, "MetaQuotes", "Terminal")
    if os.path.isdir(mq_path):
        for folder in os.listdir(mq_path):
            exe = os.path.join(mq_path, folder, "terminal64.exe")
            if os.path.exists(exe):
                return exe

    return ""


# ── Windows Task Scheduler helper ────────────────────────────

def get_task_scheduler_xml(project_path: str, python_path: str) -> str:
    """Generate Windows Task Scheduler XML for auto-starting the scheduler."""
    return f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.4" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Description>AI Forex Data Collection Scheduler</Description>
  </RegistrationInfo>
  <Triggers>
    <BootTrigger>
      <Enabled>true</Enabled>
      <Delay>PT30S</Delay>
    </BootTrigger>
    <LogonTrigger>
      <Enabled>false</Enabled>
    </LogonTrigger>
  </Triggers>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>
    <RestartOnFailure>
      <Interval>PT1M</Interval>
      <Count>999</Count>
    </RestartOnFailure>
    <Enabled>true</Enabled>
  </Settings>
  <Actions>
    <Exec>
      <Command>{python_path}</Command>
      <Arguments>-m scheduler.run_scheduler</Arguments>
      <WorkingDirectory>{project_path}</WorkingDirectory>
    </Exec>
  </Actions>
</Task>"""
