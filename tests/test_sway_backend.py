"""Unit tests for backends/_sway.py.

None of these touch a real sway session: every test monkeypatches
`_sway._run` (the single choke point for every `swaymsg` call this module
makes) with a fake that returns canned `subprocess.CompletedProcess`
results, then asserts on the exact argv built and/or the parsed return
value -- the same pattern test_linux_backend.py uses for hyprctl. This
exercises the real argument-building, parsing, and floating/tiled branching
logic without needing sway installed, which is also why these tests can run
in ordinary CI. The actual swaymsg command syntax and get_tree JSON shape
these fakes mimic were confirmed live against a real nested sway session,
not guessed from documentation -- see STATUS.md.
"""

import json
import subprocess

import pytest

from claudehands.backends import _sway


def _completed(cmd, stdout="", stderr="", returncode=0):
    return subprocess.CompletedProcess(cmd, returncode, stdout, stderr)


def _recording_run(monkeypatch, returncode=0, stdout='[{"success": true}]', stderr=""):
    calls = []

    def fake(cmd, timeout=10):
        calls.append(cmd)
        return _completed(cmd, stdout=stdout, stderr=stderr, returncode=returncode)

    monkeypatch.setattr(_sway, "_run", fake)
    return calls


def _con(
    con_id,
    pid=100,
    node_type="con",
    app_id="foot",
    window_properties=None,
    shell="xdg_shell",
    name="a window",
    rect=None,
    deco_rect=None,
    floating="auto_off",
    fullscreen_mode=0,
    focused=False,
    scratchpad_state="none",
    visible=True,
):
    return {
        "id": con_id,
        "pid": pid,
        "type": node_type,
        "app_id": app_id,
        "window_properties": window_properties,
        "shell": shell,
        "name": name,
        "rect": rect or {"x": 0, "y": 27, "width": 908, "height": 486},
        "deco_rect": deco_rect if deco_rect is not None else {"x": 0, "y": 0, "width": 908, "height": 27},
        "floating": floating,
        "fullscreen_mode": fullscreen_mode,
        "focused": focused,
        "scratchpad_state": scratchpad_state,
        "visible": visible,
        "nodes": [],
        "floating_nodes": [],
    }


def _tree(*cons):
    return {"id": 1, "type": "root", "nodes": list(cons), "floating_nodes": []}


def _mock_tree(monkeypatch, *cons):
    def fake_tree():
        return _tree(*cons)

    monkeypatch.setattr(_sway, "_tree", fake_tree)


# -- _command -----------------------------------------------------------


def test_command_raises_on_nonzero_exit(monkeypatch):
    _recording_run(monkeypatch, returncode=1, stderr="boom")
    with pytest.raises(RuntimeError, match="boom"):
        _sway._command("kill")


def test_command_raises_when_sway_reports_failure_in_reply(monkeypatch):
    _recording_run(monkeypatch, stdout=json.dumps([{"success": False, "error": "no such window"}]))
    with pytest.raises(RuntimeError, match="no such window"):
        _sway._command("[con_id=1] focus")


def test_command_succeeds_on_a_true_reply(monkeypatch):
    calls = _recording_run(monkeypatch, stdout=json.dumps([{"success": True}]))
    _sway._command("[con_id=1] focus")
    assert calls == [["swaymsg", "[con_id=1] focus"]]


# -- _normalize -----------------------------------------------------------


def test_normalize_uses_deco_rect_origin_and_combined_height():
    # Confirmed live: a window's true on-screen top-left is deco_rect's
    # (x, y), and its true total height is deco_rect's height (titlebar)
    # plus rect's height (content) -- rect's own (x, y) is offset downward
    # by the titlebar.
    node = _con(5, rect={"x": 0, "y": 77, "width": 394, "height": 272}, deco_rect={"x": 30, "y": 50, "width": 394, "height": 27})
    normalized = _sway._normalize(node)
    assert normalized["at"] == [30, 50]
    assert normalized["size"] == [394, 299]


def test_normalize_falls_back_to_rect_when_no_decoration():
    node = _con(5, rect={"x": 12, "y": 34, "width": 400, "height": 300}, deco_rect={"x": 0, "y": 0, "width": 0, "height": 0})
    normalized = _sway._normalize(node)
    assert normalized["at"] == [12, 34]
    assert normalized["size"] == [400, 300]


def test_normalize_prefers_app_id_then_window_properties_class():
    native = _con(5, app_id="zenity", window_properties=None)
    assert _sway._normalize(native)["class"] == "zenity"
    xwayland = _con(6, app_id=None, window_properties={"class": "XTerm"})
    assert _sway._normalize(xwayland)["class"] == "XTerm"


def test_normalize_maps_shell_field_to_xwayland_flag():
    assert _sway._normalize(_con(5, shell="xdg_shell"))["xwayland"] is False
    assert _sway._normalize(_con(5, shell="xwayland"))["xwayland"] is True


@pytest.mark.parametrize(
    "floating_state,expected",
    [("user_on", True), ("auto_on", True), ("user_off", False), ("auto_off", False)],
)
def test_normalize_maps_floating_states(floating_state, expected):
    assert _sway._normalize(_con(5, floating=floating_state))["floating"] is expected


# -- list_windows / active_window / client_info --------------------------


def test_list_windows_returns_normalized_entries(monkeypatch):
    _mock_tree(monkeypatch, _con(5, app_id="foot"), _con(6, app_id="zenity"))
    windows = json.loads(_sway.list_windows())
    assert [w["address"] for w in windows] == ["5", "6"]
    assert [w["class"] for w in windows] == ["foot", "zenity"]


def test_active_window_returns_the_focused_node(monkeypatch):
    _mock_tree(monkeypatch, _con(5, focused=False), _con(6, focused=True))
    active = json.loads(_sway.active_window())
    assert active["address"] == "6"


def test_active_window_raises_when_nothing_focused(monkeypatch):
    _mock_tree(monkeypatch, _con(5, focused=False))
    with pytest.raises(RuntimeError, match="focused"):
        _sway.active_window()


def test_client_info_raises_for_unknown_address(monkeypatch):
    _mock_tree(monkeypatch, _con(5))
    with pytest.raises(ValueError, match="99"):
        _sway.client_info("99")


# -- simple command dispatchers -------------------------------------------


def test_focus_window_sends_con_id_focus(monkeypatch):
    calls = _recording_run(monkeypatch)
    _sway.focus_window("5")
    assert calls == [["swaymsg", "[con_id=5] focus"]]


def test_switch_workspace_sends_plain_workspace_command(monkeypatch):
    calls = _recording_run(monkeypatch)
    _sway.switch_workspace("3")
    assert calls == [["swaymsg", "workspace 3"]]


def test_set_window_workspace_moves_without_following(monkeypatch):
    calls = _recording_run(monkeypatch)
    _sway.set_window_workspace("5", "7")
    assert calls == [["swaymsg", "[con_id=5] move container to workspace 7"]]


def test_toggle_floating_sends_toggle_command(monkeypatch):
    calls = _recording_run(monkeypatch)
    _sway.toggle_floating("5")
    assert calls == [["swaymsg", "[con_id=5] floating toggle"]]


def test_close_window_sends_kill_command(monkeypatch):
    calls = _recording_run(monkeypatch)
    _sway.close_window("5")
    assert calls == [["swaymsg", "[con_id=5] kill"]]


def test_list_workspaces_returns_raw_stdout(monkeypatch):
    calls = _recording_run(monkeypatch, stdout='[{"name": "1"}]')
    result = _sway.list_workspaces()
    assert result == '[{"name": "1"}]'
    assert calls == [["swaymsg", "-t", "get_workspaces"]]


# -- move_window / resize_window: tiled vs. floating ----------------------


def test_move_window_on_a_floating_window_sends_absolute_position(monkeypatch):
    _mock_tree(monkeypatch, _con(5, floating="user_on"))
    calls = _recording_run(monkeypatch)
    result = _sway.move_window("5", 100, 200)
    assert result == "ok"
    assert calls == [["swaymsg", "[con_id=5] move absolute position 100 200"]]


def test_move_window_on_a_tiled_window_skips_the_command(monkeypatch):
    # Confirmed live: sway's `move absolute position` errors outright on a
    # tiled window ("Only floating containers can be moved to an absolute
    # position"), unlike Hyprland's silent no-op -- so this must be skipped
    # before sending anything, not just for the return value.
    _mock_tree(monkeypatch, _con(5, floating="auto_off"))
    calls = _recording_run(monkeypatch)
    result = _sway.move_window("5", 100, 200)
    assert "tiled" in result
    assert "toggle_floating" in result
    assert calls == []


def test_resize_window_on_a_floating_window_sends_resize_set(monkeypatch):
    _mock_tree(monkeypatch, _con(5, floating="user_on"))
    calls = _recording_run(monkeypatch)
    result = _sway.resize_window("5", 400, 300)
    assert result == "ok"
    assert calls == [["swaymsg", "[con_id=5] resize set 400 300"]]


def test_resize_window_on_a_tiled_window_skips_the_command(monkeypatch):
    # Confirmed live: sway's `resize set` on a tiled window succeeds but
    # silently reinterprets bare numbers as percentage points instead of
    # pixels (per `man sway`), not an error like move -- either way, the
    # command must not be sent for a tiled window, so the caller never gets
    # a surprising wrong-unit resize.
    _mock_tree(monkeypatch, _con(5, floating="auto_off"))
    calls = _recording_run(monkeypatch)
    result = _sway.resize_window("5", 400, 300)
    assert "tiled" in result
    assert calls == []


# -- minimize / restore / maximize ----------------------------------------


def test_minimize_window_moves_to_scratchpad(monkeypatch):
    calls = _recording_run(monkeypatch)
    _sway.minimize_window("5")
    assert calls == [["swaymsg", "[con_id=5] move scratchpad"]]


def test_restore_window_shows_from_scratchpad_when_hidden(monkeypatch):
    _mock_tree(monkeypatch, _con(5, scratchpad_state="fresh", visible=False, fullscreen_mode=0))
    calls = _recording_run(monkeypatch)
    _sway.restore_window("5")
    assert calls == [["swaymsg", "[con_id=5] scratchpad show"]]


def test_restore_window_disables_fullscreen_when_fullscreen(monkeypatch):
    _mock_tree(monkeypatch, _con(5, scratchpad_state="none", visible=True, fullscreen_mode=1))
    calls = _recording_run(monkeypatch)
    _sway.restore_window("5")
    assert calls == [["swaymsg", "[con_id=5] fullscreen disable"]]


def test_restore_window_does_nothing_for_a_plain_visible_window(monkeypatch):
    _mock_tree(monkeypatch, _con(5, scratchpad_state="none", visible=True, fullscreen_mode=0))
    calls = _recording_run(monkeypatch)
    result = _sway.restore_window("5")
    assert result == "ok"
    assert calls == []


def test_maximize_window_sends_fullscreen_enable(monkeypatch):
    # Confirmed live: unlike Hyprland's toggle-only fullscreen dispatch,
    # sway's `fullscreen enable` is idempotent (calling it twice stays
    # fullscreen rather than toggling back off).
    calls = _recording_run(monkeypatch)
    _sway.maximize_window("5")
    assert calls == [["swaymsg", "[con_id=5] fullscreen enable"]]


# -- focused_window_is_xwayland --------------------------------------------


def test_focused_window_is_xwayland_true_for_xwayland_shell(monkeypatch):
    _mock_tree(monkeypatch, _con(5, focused=True, shell="xwayland"))
    assert _sway.focused_window_is_xwayland() is True


def test_focused_window_is_xwayland_false_for_native_wayland_shell(monkeypatch):
    _mock_tree(monkeypatch, _con(5, focused=True, shell="xdg_shell"))
    assert _sway.focused_window_is_xwayland() is False


def test_focused_window_is_xwayland_defaults_true_when_nothing_focused(monkeypatch):
    _mock_tree(monkeypatch, _con(5, focused=False))
    assert _sway.focused_window_is_xwayland() is True


def test_focused_window_is_xwayland_defaults_true_on_tree_failure(monkeypatch):
    def fake_tree():
        raise RuntimeError("swaymsg -t get_tree failed")

    monkeypatch.setattr(_sway, "_tree", fake_tree)
    assert _sway.focused_window_is_xwayland() is True


# -- move_mouse_uncalibrated ------------------------------------------------


def test_move_mouse_uncalibrated_sends_ydotool_absolute_move(monkeypatch):
    calls = []

    def fake_run(cmd, check, capture_output, text, timeout):
        calls.append(cmd)
        return _completed(cmd, returncode=0)

    monkeypatch.setattr(subprocess, "run", fake_run)
    _sway.move_mouse_uncalibrated(123, 456)
    assert calls == [["ydotool", "mousemove", "-a", "123", "456"]]
