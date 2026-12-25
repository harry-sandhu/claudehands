"""Unit tests for backends/_kde.py.

None of these touch a real KWin session, D-Bus, or Spectacle (the screenshot
tests replace `_kde._run` with a fake Spectacle): every other test monkeypatches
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
import struct
import subprocess
import zlib
from pathlib import Path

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


# -- screenshot ------------------------------------------------------------


def _pixel(column, row):
    """A colour that says which pixel it came from, so a crop that is off by
    even one pixel, or swaps x and y, can't pass."""
    return bytes([column, row, 77])


def _ppm(columns, rows):
    body = b"".join(_pixel(c, r) for r in range(rows) for c in range(columns))
    return b"P6\n%d %d\n255\n" % (columns, rows) + body


def _decode_png(png):
    """Rows of pixels from an unfiltered 8-bit RGB PNG, checking every
    chunk's checksum on the way."""
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    chunks, at = {}, 8
    while at < len(png):
        (size,), kind = struct.unpack(">I", png[at:at + 4]), png[at + 4:at + 8]
        data = png[at + 8:at + 8 + size]
        assert struct.unpack(">I", png[at + 8 + size:at + 12 + size]) == (zlib.crc32(kind + data),)
        chunks[kind], at = data, at + 12 + size
    assert list(chunks) == [b"IHDR", b"IDAT", b"IEND"]
    columns, rows, depth, colour, *rest = struct.unpack(">IIBBBBB", chunks[b"IHDR"])
    assert (depth, colour, rest) == (8, 2, [0, 0, 0])
    raw, stride = zlib.decompress(chunks[b"IDAT"]), 1 + columns * 3
    assert len(raw) == rows * stride
    lines = [raw[r * stride:(r + 1) * stride] for r in range(rows)]
    assert all(line[0] == 0 for line in lines)
    return [[line[1 + c * 3:4 + c * 3] for c in range(columns)] for line in lines]


def _area(columns, rows):
    """What _decode_png() should return for that range of _ppm()'s pixels."""
    return [[_pixel(c, r) for c in columns] for r in rows]


def _fake_spectacle(monkeypatch, picture, returncode=0, stderr=""):
    calls = []

    def fake(cmd, timeout=10, env=None):
        output = Path(cmd[-1])
        calls.append({"cmd": cmd, "env": env, "output": output, "folder_existed": output.parent.is_dir()})
        if picture is not None:
            output.write_bytes(picture)
        return subprocess.CompletedProcess(cmd, returncode, stdout="", stderr=stderr)

    monkeypatch.setattr(_kde.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(_kde, "_run", fake)
    return calls


def test_screenshot_full_screen_returns_spectacles_own_png(monkeypatch):
    calls = _fake_spectacle(monkeypatch, b"\x89PNG whatever")
    scripts = _recording_run_script(monkeypatch)
    assert _kde.screenshot() == b"\x89PNG whatever"
    assert calls[0]["cmd"][:-1] == [
        "/usr/bin/spectacle", "--new-instance", "--background", "--nonotify", "--fullscreen", "--output",
    ]
    assert calls[0]["output"].suffix == ".png"
    assert scripts == []  # nothing to crop, so no reason to ask KWin anything


def test_screenshot_keeps_spectacle_away_from_the_users_own_config(monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", "/home/someone/.config")
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-7")
    calls = _fake_spectacle(monkeypatch, b"x")
    _kde.screenshot()
    env, folder = calls[0]["env"], calls[0]["output"].parent
    assert env["XDG_CONFIG_HOME"] == str(folder)
    assert env["QT_FORCE_STDERR_LOGGING"] == "1"  # or its error messages go to the journal
    assert env["WAYLAND_DISPLAY"] == "wayland-7"  # the rest of the environment is still needed
    assert calls[0]["folder_existed"]
    assert not folder.exists()  # and nothing is left behind


def test_screenshot_crops_to_the_given_area(monkeypatch):
    calls = _fake_spectacle(monkeypatch, _ppm(20, 10))
    _recording_run_script(monkeypatch, return_value="[0, 0, 20, 10]")
    assert _decode_png(_kde.screenshot("3,2 5x4")) == _area(range(3, 8), range(2, 6))
    assert calls[0]["output"].suffix == ".ppm"


@pytest.mark.parametrize(
    ("picture", "desktop", "geometry", "columns", "rows"),
    [
        # 200%: the picture has twice as many pixels as KWin's own coordinates
        ((40, 20), [0, 0, 20, 10], "3,2 5x4", range(6, 16), range(4, 12)),
        # 150%, with the fractional geometry KWin reports there
        ((30, 15), [0, 0, 20, 10], "2.0,2.0 6.666666666666667x4.0", range(3, 13), range(3, 9)),
        # 150%, where every edge lands on half a pixel: KWin rounds those up
        ((30, 15), [0, 0, 20, 10], "3,3 4x4", range(5, 11), range(5, 11)),
        # a float error from KWin that Python writes in scientific notation
        ((20, 10), [0, 0, 20, 10], "-1.4210854715202004e-14,2 5x4", range(5), range(2, 6)),
        # a desktop whose top left corner isn't 0,0
        ((20, 10), [-10, -4, 20, 10], "-7,-2 5x4", range(3, 8), range(2, 6)),
        # hanging off the top left, then the bottom right: only what's visible
        ((20, 10), [0, 0, 20, 10], "-3,-2 5x4", range(2), range(2)),
        ((20, 10), [0, 0, 20, 10], "17,8 50x50", range(17, 20), range(8, 10)),
        # the whole desktop
        ((20, 10), [0, 0, 20, 10], "0,0 20x10", range(20), range(10)),
    ],
)
def test_screenshot_crop_handles_scaling_and_edges(monkeypatch, picture, desktop, geometry, columns, rows):
    _fake_spectacle(monkeypatch, _ppm(*picture))
    _recording_run_script(monkeypatch, return_value=json.dumps(desktop))
    assert _decode_png(_kde.screenshot(geometry)) == _area(columns, rows)


@pytest.mark.parametrize("geometry", ["20,0 5x5", "0,10 5x5", "-5,0 5x5", "0,-50 5x5", "3,3 0x0"])
def test_screenshot_of_an_area_off_screen_says_so(monkeypatch, geometry):
    _fake_spectacle(monkeypatch, _ppm(20, 10))
    _recording_run_script(monkeypatch, return_value="[0, 0, 20, 10]")
    with pytest.raises(RuntimeError, match="entirely off screen"):
        _kde.screenshot(geometry)


def test_screenshot_does_not_trust_spectacles_exit_code(monkeypatch):
    # In background mode Spectacle logs a warning and exits 0 when a capture fails.
    _fake_spectacle(monkeypatch, None, stderr="the compositor said no\n")
    with pytest.raises(RuntimeError, match=r"saved no picture \(exit code 0\): the compositor said no"):
        _kde.screenshot()


def test_screenshot_reports_the_end_of_a_long_error_log(monkeypatch):
    log = "".join(f"warning {n}\n" for n in range(40)) + "could not connect\n"
    _fake_spectacle(monkeypatch, None, returncode=1, stderr=log)
    with pytest.raises(RuntimeError, match=r"exit code 1\): warning 36\nwarning 37\nwarning 38\nwarning 39\ncould not connect$"):
        _kde.screenshot()


def test_screenshot_that_fails_without_a_word_still_says_so(monkeypatch):
    _fake_spectacle(monkeypatch, None)
    with pytest.raises(RuntimeError, match="it gave no reason"):
        _kde.screenshot()


def test_screenshot_rejects_a_picture_it_cannot_crop(monkeypatch):
    _fake_spectacle(monkeypatch, b"\x89PNG not a ppm")
    _recording_run_script(monkeypatch, return_value="[0, 0, 20, 10]")
    with pytest.raises(RuntimeError, match="unexpected picture format"):
        _kde.screenshot("0,0 5x5")


def test_screenshot_without_spectacle_says_what_to_install(monkeypatch):
    monkeypatch.setattr(_kde.shutil, "which", lambda name: None)
    with pytest.raises(RuntimeError, match="kde-spectacle"):
        _kde.screenshot()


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
