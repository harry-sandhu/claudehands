"""Tests that linux.py's public functions dispatch to _kde.py instead of
hyprctl whenever KDE/KWin is the active compositor (linux._KDE_ACTIVE), and
never touch hyprctl in that case. _kde.py's own real behavior (JS-snippet
building, result parsing, moveable/resizeable branching) is covered
separately in test_kde_backend.py -- these tests only check that linux.py's
dispatch points actually route to it, by monkeypatching linux._KDE_ACTIVE
True and replacing each _kde function with a fake that records how it was
called. linux._run is also monkeypatched to raise if anything calls it, so
a bug that fell through to the hyprctl path by mistake fails loudly instead
of silently calling a real (or missing) hyprctl binary.
"""

import subprocess

import pytest

from claudehands.backends import linux


@pytest.fixture(autouse=True)
def _kde_active(monkeypatch):
    monkeypatch.setattr(linux, "_KDE_ACTIVE", True)

    def _forbidden(cmd, timeout=10):
        raise AssertionError(f"linux._run should not be called when _KDE_ACTIVE: {cmd!r}")

    monkeypatch.setattr(linux, "_run", _forbidden)
    yield


def test_client_info_dispatches_to_kde(monkeypatch):
    monkeypatch.setattr(linux._kde, "client_info", lambda address: {"address": address, "called": True})
    assert linux._client_info("{abc}") == {"address": "{abc}", "called": True}


def _recording_screenshot(monkeypatch):
    calls = []
    monkeypatch.setattr(linux._kde, "screenshot", lambda geometry: calls.append(geometry) or b"picture")
    return calls


def test_screenshot_dispatches_to_kde(monkeypatch):
    calls = _recording_screenshot(monkeypatch)
    assert linux.screenshot() == b"picture"
    assert calls == [None]


def test_screenshot_of_a_window_passes_its_geometry_to_kde(monkeypatch):
    calls = _recording_screenshot(monkeypatch)
    monkeypatch.setattr(linux._kde, "client_info", lambda address: {"at": [10.5, 20], "size": [300, 400.25]})
    assert linux.screenshot(window="{abc}") == b"picture"
    assert calls == ["10.5,20 300x400.25"]


def test_screenshot_region_uses_slurp_but_not_grim_on_kde(monkeypatch):
    calls = _recording_screenshot(monkeypatch)
    commands = []

    def fake(cmd, timeout=10):
        commands.append((cmd, timeout))
        return subprocess.CompletedProcess(cmd, 0, stdout="100,100 50x50\n", stderr="")

    monkeypatch.setattr(linux, "_run", fake)
    assert linux.screenshot(region=True) == b"picture"
    assert commands == [(["slurp"], None)]
    assert calls == ["100,100 50x50"]


def test_list_windows_dispatches_to_kde(monkeypatch):
    monkeypatch.setattr(linux._kde, "list_windows", lambda: "kde-windows")
    assert linux.list_windows() == "kde-windows"


def test_active_window_dispatches_to_kde(monkeypatch):
    monkeypatch.setattr(linux._kde, "active_window", lambda: "kde-active")
    assert linux.active_window() == "kde-active"


def test_focus_window_dispatches_to_kde(monkeypatch):
    calls = []
    monkeypatch.setattr(linux._kde, "focus_window", lambda address: calls.append(address) or "ok")
    assert linux.focus_window("{abc}") == "ok"
    assert calls == ["{abc}"]


def test_switch_workspace_dispatches_to_kde(monkeypatch):
    calls = []
    monkeypatch.setattr(linux._kde, "switch_workspace", lambda ws: calls.append(ws) or "ok")
    assert linux.switch_workspace("3") == "ok"
    assert calls == ["3"]


def test_set_window_workspace_dispatches_to_kde(monkeypatch):
    calls = []
    monkeypatch.setattr(linux._kde, "set_window_workspace", lambda a, ws: calls.append((a, ws)) or "ok")
    assert linux.set_window_workspace("{abc}", "2") == "ok"
    assert calls == [("{abc}", "2")]


def test_toggle_floating_raises_on_kde_instead_of_dispatching(monkeypatch):
    # KDE has no _kde.toggle_floating at all -- this must raise, not call
    # anything on _kde or fall through to hyprctl.
    with pytest.raises(RuntimeError, match="unsupported on KDE"):
        linux.toggle_floating("{abc}")


def test_move_window_dispatches_to_kde(monkeypatch):
    calls = []
    monkeypatch.setattr(linux._kde, "move_window", lambda a, x, y: calls.append((a, x, y)) or "ok")
    assert linux.move_window("{abc}", 10, 20) == "ok"
    assert calls == [("{abc}", 10, 20)]


def test_resize_window_dispatches_to_kde(monkeypatch):
    calls = []
    monkeypatch.setattr(linux._kde, "resize_window", lambda a, w, h: calls.append((a, w, h)) or "ok")
    assert linux.resize_window("{abc}", 300, 400) == "ok"
    assert calls == [("{abc}", 300, 400)]


def test_close_window_dispatches_to_kde(monkeypatch):
    calls = []
    monkeypatch.setattr(linux._kde, "close_window", lambda a: calls.append(a) or "ok")
    assert linux.close_window("{abc}") == "ok"
    assert calls == ["{abc}"]


def test_list_workspaces_dispatches_to_kde(monkeypatch):
    monkeypatch.setattr(linux._kde, "list_workspaces", lambda: "kde-workspaces")
    assert linux.list_workspaces() == "kde-workspaces"


def test_minimize_window_dispatches_to_kde(monkeypatch):
    calls = []
    monkeypatch.setattr(linux._kde, "minimize_window", lambda a: calls.append(a) or "ok")
    assert linux.minimize_window("{abc}") == "ok"
    assert calls == ["{abc}"]


def test_restore_window_dispatches_to_kde(monkeypatch):
    calls = []
    monkeypatch.setattr(linux._kde, "restore_window", lambda a: calls.append(a) or "ok")
    assert linux.restore_window("{abc}") == "ok"
    assert calls == ["{abc}"]


def test_maximize_window_dispatches_to_kde(monkeypatch):
    calls = []
    monkeypatch.setattr(linux._kde, "maximize_window", lambda a: calls.append(a) or "ok")
    assert linux.maximize_window("{abc}") == "ok"
    assert calls == ["{abc}"]


def test_focused_window_is_xwayland_dispatches_to_kde(monkeypatch):
    monkeypatch.setattr(linux._kde, "focused_window_is_xwayland", lambda: False)
    assert linux._focused_window_is_xwayland() is False


def test_move_mouse_dispatches_to_kde(monkeypatch):
    calls = []
    monkeypatch.setattr(linux._kde, "move_mouse", lambda x, y: calls.append((x, y)))
    linux.move_mouse(100, 200)
    assert calls == [(100, 200)]


def test_get_mouse_position_dispatches_to_kde(monkeypatch):
    monkeypatch.setattr(linux._kde, "cursor_pos", lambda: (453, 257))
    assert linux.get_mouse_position() == (453, 257)
