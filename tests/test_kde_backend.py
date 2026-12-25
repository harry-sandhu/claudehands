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

import io
import json
import math
import subprocess
from pathlib import Path

import pytest
from PIL import Image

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

_BLACK, _MAGENTA = (0, 0, 0), (255, 0, 255)


def _png(image):
    out = io.BytesIO()
    image.save(out, format="PNG")
    return out.getvalue()


def _open(png):
    return Image.open(io.BytesIO(png)).convert("RGB")


def _numbered(columns, rows):
    """A picture where each pixel's colour says where it is, so a crop that is
    off by even one pixel, or swaps x and y, can't pass."""
    image = Image.new("RGB", (columns, rows))
    image.putdata([(c, r, 77) for r in range(rows) for c in range(columns)])
    return image


def _desktop_with_window(scale, window, size=(80, 60)):
    """What Spectacle saves of a `size` desktop at `scale`: black, with a
    magenta window at `window` (x, y, width, height, in logical units)."""
    x, y, w, h = window
    image = Image.new("RGB", (round(size[0] * scale), round(size[1] * scale)), _BLACK)
    box = (math.floor(x * scale + 0.5), math.floor(y * scale + 0.5),
           math.floor((x + w) * scale + 0.5), math.floor((y + h) * scale + 0.5))
    image.paste(_MAGENTA, box)
    return _png(image)


def _fake_spectacle(monkeypatch, picture, returncode=0, stderr="", desktop=(0, 0, 80, 60)):
    calls = []

    def fake(cmd, timeout=10, env=None):
        output = Path(cmd[-1])
        calls.append({"cmd": cmd, "env": env, "output": output, "folder_existed": output.parent.is_dir()})
        if picture is not None:
            output.write_bytes(picture)
        return subprocess.CompletedProcess(cmd, returncode, stdout="", stderr=stderr)

    monkeypatch.setattr(_kde.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(_kde, "_run", fake)
    _recording_run_script(monkeypatch, return_value=json.dumps(list(desktop)))
    return calls


def test_screenshot_full_screen_runs_spectacle_in_the_background(monkeypatch):
    calls = _fake_spectacle(monkeypatch, _png(_numbered(80, 60)))
    result = _open(_kde.screenshot())
    assert result.size == (80, 60)
    assert result.tobytes() == _numbered(80, 60).tobytes()  # at 100% nothing is resampled
    assert calls[0]["cmd"][:-1] == [
        "/usr/bin/spectacle", "--new-instance", "--background", "--nonotify", "--fullscreen", "--output",
    ]


def test_screenshot_keeps_spectacle_away_from_the_users_own_config(monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", "/home/someone/.config")
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-7")
    calls = _fake_spectacle(monkeypatch, _png(_numbered(80, 60)))
    _kde.screenshot()
    env, folder = calls[0]["env"], calls[0]["output"].parent
    assert env["XDG_CONFIG_HOME"] == str(folder)
    assert env["QT_FORCE_STDERR_LOGGING"] == "1"  # or its error messages go to the journal
    assert env["WAYLAND_DISPLAY"] == "wayland-7"  # the rest of the environment is still needed
    assert calls[0]["folder_existed"]
    assert not folder.exists()  # and nothing is left behind


@pytest.mark.parametrize(
    ("geometry", "desktop", "columns", "rows"),
    [
        ("3,2 5x4", (0, 0, 80, 60), range(3, 8), range(2, 6)),
        # a float error from KWin that Python writes in scientific notation
        ("-1.4210854715202004e-14,2 5x4", (0, 0, 80, 60), range(5), range(2, 6)),
        # a desktop whose top left corner isn't 0,0
        ("-7,-2 5x4", (-10, -4, 80, 60), range(3, 8), range(2, 6)),
        # hanging off the top left, then the bottom right: only what's visible
        ("-3,-2 5x4", (0, 0, 80, 60), range(2), range(2)),
        ("77,58 50x50", (0, 0, 80, 60), range(77, 80), range(58, 60)),
    ],
)
def test_screenshot_crops_to_the_exact_pixels(monkeypatch, geometry, desktop, columns, rows):
    _fake_spectacle(monkeypatch, _png(_numbered(80, 60)), desktop=desktop)
    result = _open(_kde.screenshot(geometry))
    assert result.size == (len(columns), len(rows))
    assert result.tobytes() == _numbered(80, 60).crop((columns.start, rows.start, columns.stop, rows.stop)).tobytes()


@pytest.mark.parametrize("scale", [1.25, 1.5, 1.75, 2.0])
def test_screenshot_of_a_scaled_display_is_in_logical_coordinates(monkeypatch, scale):
    window = (20, 12, 30, 24)
    _fake_spectacle(monkeypatch, _desktop_with_window(scale, window))
    screen = _open(_kde.screenshot())
    assert screen.size == (80, 60)  # one pixel per coordinate move_mouse() takes
    assert screen.getpixel((35, 24)) == _MAGENTA  # the window is where its coordinates say
    assert screen.getpixel((10, 24)) == _BLACK and screen.getpixel((35, 45)) == _BLACK


@pytest.mark.parametrize(
    ("scale", "geometry"),
    [(1.0, "20,12 30x24"), (1.5, "20,12 30x24"), (2.0, "20,12 30x24"),
     # the fractional geometry KWin reports at 150%, edges landing on half pixels
     (1.5, "20.333333333333332,12.333333333333334 30.666666666666668x24.0")],
)
def test_screenshot_of_one_window_keeps_all_of_it_and_nothing_else(monkeypatch, scale, geometry):
    x, y, w, h = (float(v) for v in geometry.replace(" ", ",").replace("x", ",").split(","))
    _fake_spectacle(monkeypatch, _desktop_with_window(scale, (x, y, w, h)))
    result = _open(_kde.screenshot(geometry))
    assert result.size == (math.floor(w + 0.5), math.floor(h + 0.5))
    assert result.getcolors() == [(result.width * result.height, _MAGENTA)]


@pytest.mark.parametrize("geometry", ["80,0 5x5", "0,60 5x5", "-5,0 5x5", "0,-50 5x5", "3,3 0x0"])
def test_screenshot_of_an_area_off_screen_says_so(monkeypatch, geometry):
    _fake_spectacle(monkeypatch, _png(_numbered(80, 60)))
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


def test_screenshot_rejects_a_geometry_it_cannot_read(monkeypatch):
    _fake_spectacle(monkeypatch, _png(_numbered(80, 60)))
    with pytest.raises(RuntimeError, match="unexpected format"):
        _kde.screenshot("10x10 at the top")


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
