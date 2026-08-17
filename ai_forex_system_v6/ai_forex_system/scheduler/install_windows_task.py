"""
scheduler/install_windows_task.py
Installs the AI Forex scheduler as a Windows Task Scheduler task.

- Starts automatically on Windows boot
- Restarts if it crashes (up to 999 times)
- Runs in background (no window)
- Survives user logout

Run:
  python scheduler\\install_windows_task.py
  python scheduler\\install_windows_task.py --remove
"""

import os
import sys
import subprocess
import argparse
from pathlib import Path


def install():
    """Install the Windows Task Scheduler task."""

    project_dir = Path(__file__).parent.parent.resolve()
    python_exe  = _find_python(project_dir)

    if not python_exe:
        print("[ERROR] Could not find Python executable")
        print("  Make sure venv is set up: python -m venv venv")
        return False

    task_name   = "AIForexScheduler"
    xml_content = _build_task_xml(project_dir, python_exe)

    # Write XML to temp file
    xml_path = project_dir / "scheduler" / "task_temp.xml"
    xml_path.write_text(xml_content, encoding="utf-16")

    print(f"  Project:    {project_dir}")
    print(f"  Python:     {python_exe}")
    print(f"  Task name:  {task_name}")

    try:
        # Delete existing task (ignore error if not exists)
        subprocess.run(
            ["schtasks", "/Delete", "/TN", task_name, "/F"],
            capture_output=True
        )

        # Create new task from XML
        result = subprocess.run(
            ["schtasks", "/Create", "/XML", str(xml_path), "/TN", task_name],
            capture_output=True, text=True
        )

        xml_path.unlink()  # clean up temp file

        if result.returncode == 0:
            print(f"  Task '{task_name}' installed successfully")
            print()
            print("  Manage the task:")
            print(f"    Start:  schtasks /Run /TN {task_name}")
            print(f"    Stop:   schtasks /End /TN {task_name}")
            print(f"    Status: schtasks /Query /TN {task_name}")
            print(f"    Remove: python scheduler\\install_windows_task.py --remove")
            print()
            print("  Or use Task Scheduler GUI:")
            print("    Win+R → taskschd.msc")
            return True
        else:
            print(f"[ERROR] schtasks failed: {result.stderr}")
            print("  Try running as Administrator")
            return False

    except FileNotFoundError:
        print("[ERROR] schtasks.exe not found — are you on Windows?")
        return False
    except Exception as e:
        print(f"[ERROR] {e}")
        if xml_path.exists():
            xml_path.unlink()
        return False


def remove():
    """Remove the Windows Task Scheduler task."""
    task_name = "AIForexScheduler"
    result = subprocess.run(
        ["schtasks", "/Delete", "/TN", task_name, "/F"],
        capture_output=True, text=True
    )
    if result.returncode == 0:
        print(f"Task '{task_name}' removed")
    else:
        print(f"Could not remove task: {result.stderr}")


def start():
    """Start the task immediately."""
    subprocess.run(["schtasks", "/Run", "/TN", "AIForexScheduler"])
    print("Task started")


def status():
    """Show task status."""
    result = subprocess.run(
        ["schtasks", "/Query", "/TN", "AIForexScheduler", "/FO", "LIST"],
        capture_output=True, text=True
    )
    print(result.stdout if result.returncode == 0 else "Task not found")


def _find_python(project_dir: Path) -> str:
    """Find the best Python executable to use."""
    candidates = [
        project_dir / "venv" / "Scripts" / "python.exe",   # venv (preferred)
        project_dir / "venv" / "Scripts" / "pythonw.exe",  # venv (no window)
        Path(sys.executable),                                # current python
    ]
    for p in candidates:
        if p.exists():
            return str(p)
    return sys.executable


def _build_task_xml(project_dir: Path, python_exe: str) -> str:
    """Generate Windows Task Scheduler XML."""
    return f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.4" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Description>AI Forex Data Collection Scheduler — runs daily data collection automatically</Description>
    <Author>AI Forex System</Author>
  </RegistrationInfo>
  <Triggers>
    <BootTrigger>
      <Enabled>true</Enabled>
      <Delay>PT30S</Delay>
    </BootTrigger>
  </Triggers>
  <Principals>
    <Principal id="Author">
      <LogonType>InteractiveToken</LogonType>
      <RunLevel>HighestAvailable</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>
    <Priority>7</Priority>
    <RestartOnFailure>
      <Interval>PT1M</Interval>
      <Count>999</Count>
    </RestartOnFailure>
    <Enabled>true</Enabled>
    <Hidden>false</Hidden>
    <RunOnlyIfIdle>false</RunOnlyIfIdle>
    <WakeToRun>false</WakeToRun>
    <RunOnlyIfNetworkAvailable>true</RunOnlyIfNetworkAvailable>
  </Settings>
  <Actions>
    <Exec>
      <Command>{python_exe}</Command>
      <Arguments>-m scheduler.run_scheduler</Arguments>
      <WorkingDirectory>{project_dir}</WorkingDirectory>
    </Exec>
  </Actions>
</Task>"""


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--remove", action="store_true")
    ap.add_argument("--start",  action="store_true")
    ap.add_argument("--status", action="store_true")
    args = ap.parse_args()

    if args.remove:
        remove()
    elif args.start:
        start()
    elif args.status:
        status()
    else:
        success = install()
        sys.exit(0 if success else 1)
