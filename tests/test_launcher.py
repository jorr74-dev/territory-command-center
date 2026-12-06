from __future__ import annotations

import importlib.util
import shutil
from pathlib import Path
from unittest.mock import Mock

import pytest

from launcher import build_streamlit_command, launch


def _assert_streamlit_command(command, interpreter, script):
    assert Path(command[0]) == interpreter
    module_index = command.index("-m")
    # Interpreter options must precede -m, not leak into Streamlit's arguments.
    assert command[1:module_index] == ["-E", "-s"]
    assert command[module_index + 1:module_index + 4] == ["streamlit", "run", str(script)]
    assert command[module_index + 4:] == [
        "--server.address=127.0.0.1",
        "--server.port=8512",
        "--server.headless=true",
        "--browser.gatherUsageStats=false",
    ]


@pytest.fixture
def isolated_launcher(tmp_path, monkeypatch):
    # Import an exact copy, never an alternate implementation or the live app.
    source = Path(__file__).resolve().parents[1] / "launcher.py"
    copied = tmp_path / "launcher.py"
    shutil.copy2(source, copied)
    spec = importlib.util.spec_from_file_location("isolated_tcc_launcher", copied)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "profile"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    monkeypatch.setattr(module.sys, "platform", "win32")
    monkeypatch.setattr(module.Path, "home", classmethod(lambda cls: tmp_path / "user"))
    return module


@pytest.mark.parametrize("marker", [".hermes-update-in-progress", ".gateway-maintenance"])
@pytest.mark.parametrize("home_source", ["explicit", "localappdata", "user_fallback"])
def test_maintenance_suppresses_spawn(isolated_launcher, tmp_path, monkeypatch, marker, home_source):
    if home_source == "explicit":
        home = tmp_path / "profile"
    elif home_source == "localappdata":
        monkeypatch.delenv("HERMES_HOME")
        home = tmp_path / "local" / "hermes"
    else:
        monkeypatch.delenv("HERMES_HOME")
        monkeypatch.delenv("LOCALAPPDATA")
        home = tmp_path / "user" / "AppData" / "Local" / "hermes"
    home.mkdir(parents=True)
    sentinel = home / marker
    sentinel.write_text("owned by updater", encoding="utf-8")
    health, opened, spawn, sleep = Mock(return_value=False), Mock(), Mock(), Mock()

    result = isolated_launcher.launch(health_check=health, open_browser=opened, spawn=spawn, sleep=sleep)

    assert result == "maintenance"
    spawn.assert_not_called()
    opened.assert_not_called()
    sleep.assert_not_called()
    health.assert_called_once_with()
    assert sentinel.read_text(encoding="utf-8") == "owned by updater"


@pytest.mark.parametrize("marker", [".hermes-update-in-progress", ".gateway-maintenance"])
def test_maintenance_keeps_healthy_app_accessible(isolated_launcher, tmp_path, marker):
    home = tmp_path / "profile"
    home.mkdir()
    sentinel = home / marker
    sentinel.write_text("keep", encoding="utf-8")
    opened, spawn, sleep = Mock(), Mock(), Mock()

    result = isolated_launcher.launch(health_check=lambda: True, open_browser=opened, spawn=spawn, sleep=sleep)

    assert result == "existing"
    opened.assert_called_once_with(isolated_launcher.URL)
    spawn.assert_not_called()
    sleep.assert_not_called()
    assert sentinel.read_text(encoding="utf-8") == "keep"


@pytest.mark.parametrize("expected", ["existing", "started", "timeout"])
def test_normal_launch_outcomes(isolated_launcher, expected):
    health = Mock(side_effect=[False, True]) if expected == "started" else Mock(return_value=expected == "existing")
    opened, spawn, sleep = Mock(), Mock(), Mock()

    result = isolated_launcher.launch(health_check=health, open_browser=opened, spawn=spawn, sleep=sleep)

    assert result == expected
    if expected == "existing":
        spawn.assert_not_called()
        sleep.assert_not_called()
    else:
        spawn.assert_called_once()
        command = spawn.call_args.args[0]
        _assert_streamlit_command(command, isolated_launcher.SERVICE_PYTHON, isolated_launcher.APP)
        assert sleep.call_count == (1 if expected == "started" else 60)
    if expected == "timeout":
        opened.assert_not_called()
        assert health.call_count == 61
    else:
        opened.assert_called_once_with(isolated_launcher.URL)


@pytest.mark.parametrize("marker", [".hermes-update-in-progress", ".gateway-maintenance"])
def test_explicit_home_ignores_other_home_markers(isolated_launcher, tmp_path, marker):
    other_home = tmp_path / "local" / "hermes"
    other_home.mkdir(parents=True)
    sentinel = other_home / marker
    sentinel.write_text("other profile", encoding="utf-8")
    spawn = Mock()

    result = isolated_launcher.launch(health_check=Mock(side_effect=[False, True]), open_browser=Mock(), spawn=spawn, sleep=Mock())

    assert result == "started"
    spawn.assert_called_once()
    assert sentinel.read_text(encoding="utf-8") == "other profile"


def test_build_streamlit_command_binds_only_to_loopback():
    command = build_streamlit_command(Path("C:/app/pythonw.exe"), Path("C:/app/app.py"))

    _assert_streamlit_command(command, Path("C:/app/pythonw.exe"), Path("C:/app/app.py"))


def test_launch_opens_existing_healthy_server_without_spawning():
    opened: list[str] = []
    spawned: list[list[str]] = []

    result = launch(
        health_check=lambda: True,
        open_browser=opened.append,
        spawn=lambda command: spawned.append(command),
        sleep=lambda _seconds: None,
    )

    assert result == "existing"
    assert opened == ["http://127.0.0.1:8512"]
    assert spawned == []
