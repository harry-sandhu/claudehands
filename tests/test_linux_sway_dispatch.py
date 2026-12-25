"""Tests that linux.py's public functions dispatch to _sway.py instead of
hyprctl whenever Sway is the active compositor (linux._SWAY_ACTIVE), and
never touch hyprctl in that case. _sway.py's own real behavior (command
syntax, JSON parsing, floating/tiled branching) is covered separately in
test_sway_backend.py -- these tests only check that linux.py's dispatch
points actually route to it, by monkeypatching linux._SWAY_ACTIVE True and
replacing each _sway function with a fake that records how it was called.
linux._run is also monkeypatched to raise if anything calls it, so a bug
that fell through to the hyprctl path by mistake fails loudly instead of
silently calling a real (or missing) hyprctl binary.
"""

from unittest.mock import MagicMock

import pytest

from nimblehands.backends import linux


@pytest.fixture(autouse=True)
def _sway_active(monkeypatch):
    monkeypatch.setattr(linux, "_SWAY_ACTIVE", True)

    def _forbidden(cmd, timeout=10):
        raise AssertionError(f"linux._run should not be called when _SWAY_ACTIVE: {cmd!r}")

    monkeypatch.setattr(linux, "_run", _forbidden)
    yield


def test_client_info_dispatches_to_sway(monkeypatch):
    monkeypatch.setattr(linux._sway, "client_info", lambda address: {"address": address, "called": True})
    assert linux._client_info("5") == {"address": "5", "called": True}


def test_list_windows_dispatches_to_sway(monkeypatch):
    monkeypatch.setattr(linux._sway, "list_windows", lambda: "sway-windows")
    assert linux.list_windows() == "sway-windows"


def test_active_window_dispatches_to_sway(monkeypatch):
    monkeypatch.setattr(linux._sway, "active_window", lambda: "sway-active")
    assert linux.active_window() == "sway-active"


def test_focus_window_dispatches_to_sway(monkeypatch):
    calls = []
    monkeypatch.setattr(linux._sway, "focus_window", lambda address: calls.append(address) or "ok")
    assert linux.focus_window("5") == "ok"
    assert calls == ["5"]


def test_switch_workspace_dispatches_to_sway(monkeypatch):
    calls = []
    monkeypatch.setattr(linux._sway, "switch_workspace", lambda ws: calls.append(ws) or "ok")
    assert linux.switch_workspace("3") == "ok"
    assert calls == ["3"]


def test_set_window_workspace_dispatches_to_sway(monkeypatch):
    calls = []
    monkeypatch.setattr(linux._sway, "set_window_workspace", lambda a, ws: calls.append((a, ws)) or "ok")
    assert linux.set_window_workspace("5", "7") == "ok"
    assert calls == [("5", "7")]


def test_toggle_floating_dispatches_to_sway(monkeypatch):
    calls = []
    monkeypatch.setattr(linux._sway, "toggle_floating", lambda a: calls.append(a) or "ok")
    assert linux.toggle_floating("5") == "ok"
    assert calls == ["5"]


def test_move_window_dispatches_to_sway(monkeypatch):
    calls = []
    monkeypatch.setattr(linux._sway, "move_window", lambda a, x, y: calls.append((a, x, y)) or "ok")
    assert linux.move_window("5", 10, 20) == "ok"
    assert calls == [("5", 10, 20)]


def test_resize_window_dispatches_to_sway(monkeypatch):
    calls = []
    monkeypatch.setattr(linux._sway, "resize_window", lambda a, w, h: calls.append((a, w, h)) or "ok")
    assert linux.resize_window("5", 300, 400) == "ok"
    assert calls == [("5", 300, 400)]


def test_close_window_dispatches_to_sway(monkeypatch):
    calls = []
    monkeypatch.setattr(linux._sway, "close_window", lambda a: calls.append(a) or "ok")
    assert linux.close_window("5") == "ok"
    assert calls == ["5"]


def test_list_workspaces_dispatches_to_sway(monkeypatch):
    monkeypatch.setattr(linux._sway, "list_workspaces", lambda: "sway-workspaces")
    assert linux.list_workspaces() == "sway-workspaces"


def test_minimize_window_dispatches_to_sway(monkeypatch):
    calls = []
    monkeypatch.setattr(linux._sway, "minimize_window", lambda a: calls.append(a) or "ok")
    assert linux.minimize_window("5") == "ok"
    assert calls == ["5"]


def test_restore_window_dispatches_to_sway(monkeypatch):
    calls = []
    monkeypatch.setattr(linux._sway, "restore_window", lambda a: calls.append(a) or "ok")
    assert linux.restore_window("5") == "ok"
    assert calls == ["5"]


def test_maximize_window_dispatches_to_sway(monkeypatch):
    calls = []
    monkeypatch.setattr(linux._sway, "maximize_window", lambda a: calls.append(a) or "ok")
    assert linux.maximize_window("5") == "ok"
    assert calls == ["5"]


def test_focused_window_is_xwayland_dispatches_to_sway(monkeypatch):
    monkeypatch.setattr(linux._sway, "focused_window_is_xwayland", lambda: False)
    assert linux._focused_window_is_xwayland() is False


def test_move_mouse_places_the_virtual_pointer_within_the_output_layout(monkeypatch):
    calls = []
    pointer = MagicMock()
    pointer.motion_absolute.side_effect = lambda *args: calls.append(args)
    monkeypatch.setattr(linux._sway, "layout_box", lambda: (-800, 0, 2080, 720))
    monkeypatch.setattr(linux._wayland_input, "get_virtual_pointer", lambda: pointer)
    linux.move_mouse(100, 200)
    linux.move_mouse(-5000, 5000)  # off the layout: clamped, not wrapped
    assert calls == [(900, 200, 2080, 720), (0, 719, 2080, 720)]


def test_move_mouse_falls_back_to_ydotool_without_the_virtual_pointer(monkeypatch):
    calls = []

    def _unavailable():
        raise linux._wayland_input.ProtocolUnavailable("no")

    monkeypatch.setattr(linux._sway, "layout_box", lambda: (0, 0, 1280, 720))
    monkeypatch.setattr(linux._wayland_input, "get_virtual_pointer", _unavailable)
    monkeypatch.setattr(linux._sway, "move_mouse_uncalibrated", lambda x, y: calls.append((x, y)))
    linux.move_mouse(100, 200)
    assert calls == [(100, 200)]


def test_get_mouse_position_is_unsupported_on_sway():
    with pytest.raises(RuntimeError, match="unsupported on Sway"):
        linux.get_mouse_position()
