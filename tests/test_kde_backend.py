"""Unit tests for backends/_kde.py.

None of these touch a real KWin session or D-Bus: every test monkeypatches
`_kde._run_script` (the single choke point every KWin-scripting call this
module makes goes through -- see _run_script()'s own docstring for why a
KWin script's result has to come back this way at all) with a fake that
records the JS it was asked to run and returns a canned string, then
asserts on what was sent and/or the parsed return value -- the same pattern
test_sway_backend.py uses for swaymsg. This exercises the real JS-snippet
building and result parsing/branching logic without needing KWin or qdbus
installed, which is also why these tests can run in ordinary CI. The actual
KWin scripting API shape these fakes mimic (frameGeometry, internalId,
moveable/resizeable, setMaximize, workspace.cursorPos/activeScreen, ...) was
confirmed live against a real nested KWin 6.8.4 session, not guessed from
docs -- see STATUS.md.
"""

import json

import pytest

from claudehands.backends import _kde


def _recording_run_script(monkeypatch, return_value="ok"):
    calls = []

    def fake(js_body, timeout=5.0):
        calls.append(js_body)
        return return_value

    monkeypatch.setattr(_kde, "_run_script", fake)
    return calls


@pytest.fixture(autouse=True)
def _reset_cursor_scale_cache(monkeypatch):
    monkeypatch.setattr(_kde, "_cursor_scale", None)
    monkeypatch.setattr(_kde, "_cursor_scale_screen", None)


# -- client_info / list_windows / active_window --------------------------


def test_client_info_looks_up_by_address_and_parses_result(monkeypatch):
    fake_json = json.dumps({"address": "{abc}", "at": [1, 2], "size": [3, 4]})
    calls = _recording_run_script(monkeypatch, return_value=fake_json)
    result = _kde.client_info("{abc}")
    assert result == json.loads(fake_json)
    assert json.dumps("{abc}") in calls[0]


def test_list_windows_returns_raw_result(monkeypatch):
    _recording_run_script(monkeypatch, return_value="[1,2]")
    assert _kde.list_windows() == "[1,2]"


def test_active_window_returns_raw_result(monkeypatch):
    _recording_run_script(monkeypatch, return_value='{"address": "{x}"}')
    assert _kde.active_window() == '{"address": "{x}"}'


# -- focus_window / switch_workspace / set_window_workspace ---------------


def test_focus_window_sends_address_lookup_and_returns_ok(monkeypatch):
    calls = _recording_run_script(monkeypatch)
    assert _kde.focus_window("{abc}") == "ok"
    assert json.dumps("{abc}") in calls[0]
    assert "workspace.activeWindow = target" in calls[0]


def test_switch_workspace_matches_by_number_when_digit(monkeypatch):
    calls = _recording_run_script(monkeypatch)
    assert _kde.switch_workspace("3") == "ok"
    assert "d.x11DesktopNumber === 3" in calls[0]


def test_switch_workspace_matches_by_name_when_not_digit(monkeypatch):
    calls = _recording_run_script(monkeypatch)
    assert _kde.switch_workspace("my-desktop") == "ok"
    assert "d.name === " + json.dumps("my-desktop") in calls[0]


def test_set_window_workspace_moves_without_switching_current_desktop(monkeypatch):
    calls = _recording_run_script(monkeypatch)
    assert _kde.set_window_workspace("{abc}", "2") == "ok"
    assert "target.desktops = [desktop]" in calls[0]
    assert "workspace.currentDesktop" not in calls[0]


# -- move_window / resize_window: moveable/resizeable constraint checks ---


def test_move_window_sets_frame_geometry_when_moveable(monkeypatch):
    calls = _recording_run_script(monkeypatch, return_value="ok")
    result = _kde.move_window("{abc}", 10, 20)
    assert result == "ok"
    assert "target.frameGeometry = {x: 10, y: 20" in calls[0]


def test_move_window_reports_not_moveable_without_raising(monkeypatch):
    _recording_run_script(monkeypatch, return_value="NOT_MOVEABLE")
    result = _kde.move_window("{abc}", 10, 20)
    assert "not moveable" in result


def test_resize_window_sets_frame_geometry_when_resizeable(monkeypatch):
    calls = _recording_run_script(monkeypatch, return_value="ok")
    result = _kde.resize_window("{abc}", 300, 400)
    assert result == "ok"
    assert "width: 300" in calls[0]
    assert "height: 400" in calls[0]


def test_resize_window_reports_not_resizeable_without_raising(monkeypatch):
    _recording_run_script(monkeypatch, return_value="NOT_RESIZEABLE")
    result = _kde.resize_window("{abc}", 300, 400)
    assert "not resizeable" in result


# -- close / list_workspaces / minimize / restore / maximize --------------


def test_close_window_calls_close_window_method(monkeypatch):
    calls = _recording_run_script(monkeypatch)
    assert _kde.close_window("{abc}") == "ok"
    assert "target.closeWindow()" in calls[0]


def test_list_workspaces_returns_raw_native_shape(monkeypatch):
    _recording_run_script(monkeypatch, return_value='[{"id": "{d1}"}]')
    assert _kde.list_workspaces() == '[{"id": "{d1}"}]'


def test_minimize_window_sets_minimized_true(monkeypatch):
    calls = _recording_run_script(monkeypatch)
    assert _kde.minimize_window("{abc}") == "ok"
    assert "target.minimized = true" in calls[0]


def test_restore_window_checks_both_minimized_and_maximized_state(monkeypatch):
    calls = _recording_run_script(monkeypatch)
    assert _kde.restore_window("{abc}") == "ok"
    assert "target.minimized = false" in calls[0]
    assert "target.setMaximize(false, false)" in calls[0]


def test_maximize_window_calls_set_maximize_true_true(monkeypatch):
    calls = _recording_run_script(monkeypatch)
    assert _kde.maximize_window("{abc}") == "ok"
    assert "target.setMaximize(true, true)" in calls[0]


# -- focused_window_is_xwayland --------------------------------------------


def test_focused_window_is_xwayland_true_when_script_reports_true(monkeypatch):
    _recording_run_script(monkeypatch, return_value="true")
    assert _kde.focused_window_is_xwayland() is True


def test_focused_window_is_xwayland_false_when_script_reports_false(monkeypatch):
    _recording_run_script(monkeypatch, return_value="false")
    assert _kde.focused_window_is_xwayland() is False


def test_focused_window_is_xwayland_defaults_true_on_script_failure(monkeypatch):
    def fake(js_body, timeout=5.0):
        raise RuntimeError("KWin script produced no result within 5.0s")

    monkeypatch.setattr(_kde, "_run_script", fake)
    assert _kde.focused_window_is_xwayland() is True


# -- cursor_pos / _active_screen -------------------------------------------


def test_cursor_pos_parses_x_y_from_script_result(monkeypatch):
    _recording_run_script(monkeypatch, return_value='{"x": 453, "y": 257}')
    assert _kde.cursor_pos() == (453, 257)


def test_active_screen_parses_dict_from_script_result(monkeypatch):
    _recording_run_script(
        monkeypatch, return_value='{"name": "WL-0", "geometry": {"x": 0, "y": 0, "width": 1920, "height": 1080}}'
    )
    screen = _kde._active_screen()
    assert screen["name"] == "WL-0"
    assert screen["geometry"]["width"] == 1920


# -- _calibrate_ydotool_scale / move_mouse ---------------------------------


def test_calibrate_ydotool_scale_computes_ratio_from_readback(monkeypatch):
    def fake_run_script(js_body, timeout=5.0):
        if "activeScreen" in js_body:
            return json.dumps({"name": "WL-0", "geometry": {"x": 0, "y": 0, "width": 1920, "height": 1080}})
        if "cursorPos" in js_body:
            return json.dumps({"x": 960, "y": 540})
        raise AssertionError(f"unexpected script: {js_body!r}")

    monkeypatch.setattr(_kde, "_run_script", fake_run_script)

    ydotool_calls = []

    def fake_run(cmd, timeout=10):
        ydotool_calls.append(cmd)
        import subprocess

        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(_kde, "_run", fake_run)

    scale_x, scale_y = _kde._calibrate_ydotool_scale()
    # reference point is (1920//4, 1080//4) = (480, 270); readback (960, 540)
    # is exactly 2x in both axes.
    assert scale_x == pytest.approx(2.0)
    assert scale_y == pytest.approx(2.0)
    assert ydotool_calls == [["ydotool", "mousemove", "-a", "480", "270"]]


def test_calibrate_ydotool_scale_caches_per_screen(monkeypatch):
    # The active screen is re-checked every call (to detect a monitor/
    # resolution change), but the actual ydotool calibration move + cursor
    # readback is skipped once a cached scale for that screen exists.
    monkeypatch.setattr(
        _kde,
        "_active_screen",
        lambda: {"name": "WL-0", "geometry": {"x": 0, "y": 0, "width": 1920, "height": 1080}},
    )

    import subprocess

    run_calls = []
    monkeypatch.setattr(
        _kde, "_run", lambda cmd, timeout=10: (run_calls.append(cmd), subprocess.CompletedProcess(cmd, 0, "", ""))[1]
    )
    monkeypatch.setattr(_kde, "cursor_pos", lambda: (480, 270))

    _kde._calibrate_ydotool_scale()
    _kde._calibrate_ydotool_scale()
    assert len(run_calls) == 1


def test_move_mouse_sends_scale_corrected_absolute_move(monkeypatch):
    monkeypatch.setattr(_kde, "_cursor_scale", (2.0, 2.0))
    monkeypatch.setattr(_kde, "_cursor_scale_screen", ("WL-0", 1920, 1080))
    monkeypatch.setattr(_kde, "_active_screen", lambda: {"name": "WL-0", "geometry": {"width": 1920, "height": 1080}})

    import subprocess

    calls = []

    def fake_run(cmd, timeout=10):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(_kde, "_run", fake_run)

    _kde.move_mouse(400, 400)
    assert calls == [["ydotool", "mousemove", "-a", "200", "200"]]
