from __future__ import annotations

import os
import subprocess
import sys
import time
import urllib.request
import webbrowser
from collections.abc import Callable
from pathlib import Path


ROOT = Path(__file__).resolve().parent
APP = ROOT / "app.py"
URL = "http://127.0.0.1:8512"
HEALTH_URL = f"{URL}/_stcore/health"
# Interpreter that owns the dashboard's dependencies; override with TCC_SERVICE_PYTHON.
def _default_service_python() -> Path:
    configured = os.getenv('TCC_SERVICE_PYTHON')
    if configured:
        return Path(configured)
    executable = Path(sys.executable)
    pythonw = executable.with_name('pythonw.exe')
    # Prefer the windowless interpreter on Windows so the launcher never flashes a console.
    return pythonw if executable.name.lower() == 'python.exe' and pythonw.exists() else executable


SERVICE_PYTHON = _default_service_python()


def service_environment() -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k.upper() not in
           {'PYTHONPATH', 'PYTHONHOME', 'VIRTUAL_ENV', '__PYVENV_LAUNCHER__'}}
    env['PYTHONNOUSERSITE'] = '1'
    env['PYTHONDONTWRITEBYTECODE'] = '1'
    return env


def build_streamlit_command(python_executable: Path, app_path: Path) -> list[str]:
    return [
        str(python_executable),
        "-E",
        "-s",
        "-m",
        "streamlit",
        "run",
        str(app_path),
        "--server.address=127.0.0.1",
        "--server.port=8512",
        "--server.headless=true",
        "--browser.gatherUsageStats=false",
    ]


def server_is_healthy() -> bool:
    try:
        with urllib.request.urlopen(HEALTH_URL, timeout=1.5) as response:
            return response.status == 200 and response.read().strip().lower() == b"ok"
    except Exception:
        return False


def _spawn(command: list[str]) -> subprocess.Popen[bytes]:
    flags = 0
    if sys.platform == "win32":
        flags = subprocess.CREATE_NO_WINDOW | subprocess.DETACHED_PROCESS
    return subprocess.Popen(
        command,
        cwd=ROOT,
        env=service_environment(),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=flags,
    )


def launch(
    *,
    health_check: Callable[[], bool] = server_is_healthy,
    open_browser: Callable[[str], object] = webbrowser.open,
    spawn: Callable[[list[str]], object] = _spawn,
    sleep: Callable[[float], None] = time.sleep,
) -> str:
    if health_check():
        open_browser(URL)
        return "existing"

    # Reuse a healthy app above, but never start one during Hermes maintenance.
    # Desktop shortcuts may not inherit HERMES_HOME; match the native default.
    configured_home = os.environ.get("HERMES_HOME", "").strip()
    if configured_home:
        hermes_home = Path(configured_home).expanduser()
    elif sys.platform == "win32":
        local_appdata = os.environ.get("LOCALAPPDATA", "").strip()
        base = Path(local_appdata) if local_appdata else Path.home() / "AppData" / "Local"
        hermes_home = base / "hermes"
    else:
        hermes_home = Path.home() / ".hermes"
    if any((hermes_home / marker).exists() for marker in (
        ".hermes-update-in-progress", ".gateway-maintenance"
    )):
        return "maintenance"

    executable = SERVICE_PYTHON
    if executable.name.lower() == "python.exe":
        pythonw = executable.with_name("pythonw.exe")
        if pythonw.exists():
            executable = pythonw
    spawn(build_streamlit_command(executable, APP))
    for _ in range(60):
        sleep(0.5)
        if health_check():
            open_browser(URL)
            return "started"
    return "timeout"


if __name__ == "__main__":
    launch()
