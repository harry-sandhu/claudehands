"""Unit tests for backends/linux.py.

None of these touch a real compositor or ydotoold: every test monkeypatches
`linux._run` (the single choke point for every external command this
backend runs) with a fake that returns canned `subprocess.CompletedProcess`
results, then asserts on the exact argv built and/or the parsed return
value. This exercises the real argument-building, parsing, validation, and
fallback logic in linux.py without needing Hyprland/ydotool installed,
which is also why these tests can run in ordinary CI.
"""

import json
import re
import subprocess
from pathlib import Path

import pytest

from nimblehands.backends import linux


@pytest.fixture(autouse=True)
def _reset_ydotool_scale_cache():
    """The calibration cache is module-level state shared across tests --
    reset it before and after every test so none of them leak into another."""
    linux._ydotool_scale = None
    linux._ydotool_scale_monitor = None
    yield
    linux._ydotool_scale = None
    linux._ydotool_scale_monitor = None


def _completed(cmd, stdout="", stderr="", returncode=0):
    return subprocess.CompletedProcess(cmd, returncode, stdout, stderr)


def _recording_run(monkeypatch, returncode=0, stdout="ok", stderr=""):
    """Patch linux._run with a fake that records every command it's called
    with and always returns the same canned result."""
    calls = []

    def fake(cmd, timeout=10):
        calls.append(cmd)
        return _completed(cmd, stdout=stdout, stderr=stderr, returncode=returncode)

    monkeypatch.setattr(linux, "_run", fake)
    return calls


# -- _lua_str / _check_dispatch_arg -----------------------------------------


def test_lua_str_escapes_dangerous_characters():
    raw = "it's\\a\nb\rc\x00d"
    quoted = linux._lua_str(raw)
    assert quoted[0] == "'" and quoted[-1] == "'"
    inner = quoted[1:-1]
    assert "\n" not in inner
    assert "\r" not in inner
    assert "\x00" not in inner
    assert "\\n" in inner
    assert "\\r" in inner
    assert "\\0" in inner
    assert "\\'" in inner
    assert "\\\\" in inner


def test_check_dispatch_arg_allows_plain_value():
    linux._check_dispatch_arg("plain-value", "thing")  # must not raise


def test_check_dispatch_arg_rejects_comma():
    with pytest.raises(ValueError):
        linux._check_dispatch_arg("a,b", "thing")


@pytest.mark.parametrize(
    "call",
    [
        lambda: linux.move_window("addr,x", 1, 2),
        lambda: linux.resize_window("addr,x", 1, 2),
        lambda: linux.set_window_workspace("addr,x", "3"),
        lambda: linux.set_window_workspace("addr", "ws,x"),
    ],
)
def test_comma_in_dispatch_arg_is_rejected_before_touching_the_subprocess(monkeypatch, call):
    calls = _recording_run(monkeypatch)
    with pytest.raises(ValueError):
        call()
    assert calls == []


def test_move_window_builds_expected_dispatch(monkeypatch):
    client = _client("0xabc")
    client["floating"] = True
    calls = []

    def fake(cmd, timeout=10):
        calls.append(cmd)
        if cmd[:2] == ["hyprctl", "clients"]:
            return _completed(cmd, stdout=json.dumps([client]))
        return _completed(cmd, stdout="ok")

    monkeypatch.setattr(linux, "_run", fake)
    result = linux.move_window("0xabc", 10, 20)
    dispatch_calls = [c for c in calls if c[:2] == ["hyprctl", "dispatch"]]
    assert dispatch_calls == [["hyprctl", "dispatch", "movewindowpixel", "exact 10 20,address:0xabc"]]
    assert result == "ok"


def test_move_window_on_a_tiled_window_reports_no_visible_effect(monkeypatch):
    client = _client("0xabc")
    client["floating"] = False

    def fake(cmd, timeout=10):
        if cmd[:2] == ["hyprctl", "clients"]:
            return _completed(cmd, stdout=json.dumps([client]))
        return _completed(cmd, stdout="ok")

    monkeypatch.setattr(linux, "_run", fake)
    result = linux.move_window("0xabc", 10, 20)
    assert "tiled" in result
    assert "toggle_floating" in result


def test_resize_window_on_a_tiled_window_reports_no_visible_effect(monkeypatch):
    client = _client("0xabc")
    client["floating"] = False

    def fake(cmd, timeout=10):
        if cmd[:2] == ["hyprctl", "clients"]:
            return _completed(cmd, stdout=json.dumps([client]))
        return _completed(cmd, stdout="ok")

    monkeypatch.setattr(linux, "_run", fake)
    result = linux.resize_window("0xabc", 800, 600)
    assert "tiled" in result
    assert "toggle_floating" in result


# -- minimize / maximize / restore -------------------------------------------


def _client(address, workspace_type="normal", workspace_id=3, fullscreen=0):
    return {
        "address": address,
        "workspace": {"id": workspace_id, "type": workspace_type, "name": str(workspace_id)},
        "fullscreen": fullscreen,
    }


def test_minimize_window_moves_to_special_workspace(monkeypatch):
    calls = _recording_run(monkeypatch)
    linux.minimize_window("0xabc")
    assert calls == [["hyprctl", "dispatch", "movetoworkspacesilent", "special:minimized,address:0xabc"]]


def test_maximize_window_focuses_then_toggles_fullscreen(monkeypatch):
    calls = _recording_run(monkeypatch)
    linux.maximize_window("0xabc")
    assert calls == [
        ["hyprctl", "dispatch", "focuswindow", "address:0xabc"],
        ["hyprctl", "dispatch", "fullscreen", "1"],
    ]


def test_restore_window_undoes_minimize_by_moving_workspace(monkeypatch):
    # A regression test for the real bug found by an independent review:
    # restore_window() used to only handle the minimize case, so calling it
    # after maximize_window() silently left a window stuck maximized.
    monitor = {"name": "A", "focused": True, "x": 0, "y": 0, "width": 1000, "height": 1000, "activeWorkspace": {"id": 5}}
    client = _client("0xabc", workspace_type="special", fullscreen=0)
    calls = []

    def fake(cmd, timeout=10):
        calls.append(cmd)
        if cmd[:2] == ["hyprctl", "clients"]:
            return _completed(cmd, stdout=json.dumps([client]))
        if cmd[:2] == ["hyprctl", "monitors"]:
            return _completed(cmd, stdout=json.dumps([monitor]))
        return _completed(cmd, stdout="ok")

    monkeypatch.setattr(linux, "_run", fake)
    linux.restore_window("0xabc")
    dispatch_calls = [c for c in calls if c[:2] == ["hyprctl", "dispatch"]]
    assert dispatch_calls == [["hyprctl", "dispatch", "movetoworkspacesilent", "5,address:0xabc"]]


def test_restore_window_undoes_maximize_by_toggling_fullscreen_off(monkeypatch):
    # The actual bug: a maximized-but-not-minimized window stayed on its
    # normal workspace, so the old restore_window() (which only ever moved
    # workspaces) never touched its fullscreen state at all.
    client = _client("0xabc", workspace_type="normal", fullscreen=2)
    calls = []

    def fake(cmd, timeout=10):
        calls.append(cmd)
        if cmd[:2] == ["hyprctl", "clients"]:
            return _completed(cmd, stdout=json.dumps([client]))
        return _completed(cmd, stdout="ok")

    monkeypatch.setattr(linux, "_run", fake)
    linux.restore_window("0xabc")
    dispatch_calls = [c for c in calls if c[:2] == ["hyprctl", "dispatch"]]
    assert dispatch_calls == [
        ["hyprctl", "dispatch", "focuswindow", "address:0xabc"],
        ["hyprctl", "dispatch", "fullscreen", "1"],
    ]


def test_restore_window_handles_both_minimized_and_maximized(monkeypatch):
    monitor = {"name": "A", "focused": True, "x": 0, "y": 0, "width": 1000, "height": 1000, "activeWorkspace": {"id": 5}}
    client = _client("0xabc", workspace_type="special", fullscreen=2)
    calls = []

    def fake(cmd, timeout=10):
        calls.append(cmd)
        if cmd[:2] == ["hyprctl", "clients"]:
            return _completed(cmd, stdout=json.dumps([client]))
        if cmd[:2] == ["hyprctl", "monitors"]:
            return _completed(cmd, stdout=json.dumps([monitor]))
        return _completed(cmd, stdout="ok")

    monkeypatch.setattr(linux, "_run", fake)
    linux.restore_window("0xabc")
    dispatch_calls = [c for c in calls if c[:2] == ["hyprctl", "dispatch"]]
    assert ["hyprctl", "dispatch", "movetoworkspacesilent", "5,address:0xabc"] in dispatch_calls
    assert ["hyprctl", "dispatch", "fullscreen", "1"] in dispatch_calls


def test_restore_window_is_a_noop_when_already_normal(monkeypatch):
    client = _client("0xabc", workspace_type="normal", fullscreen=0)
    calls = []

    def fake(cmd, timeout=10):
        calls.append(cmd)
        if cmd[:2] == ["hyprctl", "clients"]:
            return _completed(cmd, stdout=json.dumps([client]))
        raise AssertionError(f"unexpected dispatch for an already-restored window: {cmd}")

    monkeypatch.setattr(linux, "_run", fake)
    assert linux.restore_window("0xabc") == "ok"


# -- _dispatch (mainline / Lua fallback) ------------------------------------


def test_dispatch_mainline_success(monkeypatch):
    calls = _recording_run(monkeypatch)
    result = linux.focus_window("0xdead")
    assert result == "ok"
    assert calls == [["hyprctl", "dispatch", "focuswindow", "address:0xdead"]]


def test_dispatch_falls_back_to_lua_when_mainline_errors_with_hint(monkeypatch):
    calls = []

    def fake(cmd, timeout=10):
        calls.append(cmd)
        if cmd[-1].startswith("hl.dsp"):
            return _completed(cmd, stdout="ok")
        return _completed(cmd, stderr="hl.dispatch error: no such dispatcher", returncode=1)

    monkeypatch.setattr(linux, "_run", fake)
    result = linux.focus_window("0xdead")
    assert result == "ok"
    assert len(calls) == 2
    assert calls[1][-1].startswith("hl.dsp.focus(")


def test_dispatch_raises_when_mainline_errors_without_hint(monkeypatch):
    monkeypatch.setattr(
        linux, "_run", lambda cmd, timeout=10: _completed(cmd, stderr="some other error", returncode=1)
    )
    with pytest.raises(RuntimeError):
        linux.focus_window("0xdead")


# -- _cursorpos --------------------------------------------------------------


@pytest.mark.parametrize(
    "stdout,expected",
    [
        ("623, 707", (623, 707)),
        ("623,707", (623, 707)),
        ("  623 , 707  \n", (623, 707)),
        ("-10,-20", (-10, -20)),
    ],
)
def test_cursorpos_parses_various_formats(monkeypatch, stdout, expected):
    monkeypatch.setattr(linux, "_run", lambda cmd, timeout=10: _completed(cmd, stdout=stdout))
    assert linux._cursorpos() == expected


def test_cursorpos_raises_on_unparseable_output(monkeypatch):
    monkeypatch.setattr(linux, "_run", lambda cmd, timeout=10: _completed(cmd, stdout="garbage"))
    with pytest.raises(RuntimeError):
        linux._cursorpos()


# -- _focused_monitor ---------------------------------------------------------


def test_focused_monitor_returns_the_focused_one(monkeypatch):
    monitors = [
        {"name": "A", "focused": False, "x": 0, "y": 0, "width": 1920, "height": 1080},
        {"name": "B", "focused": True, "x": 1920, "y": 0, "width": 1280, "height": 720},
    ]
    monkeypatch.setattr(linux, "_run", lambda cmd, timeout=10: _completed(cmd, stdout=json.dumps(monitors)))
    assert linux._focused_monitor()["name"] == "B"


def test_focused_monitor_falls_back_to_cursor_containing_monitor(monkeypatch):
    monitors = [
        {"name": "A", "focused": False, "x": 0, "y": 0, "width": 1920, "height": 1080},
        {"name": "B", "focused": False, "x": 1920, "y": 0, "width": 1280, "height": 720},
    ]

    def fake(cmd, timeout=10):
        if cmd[:2] == ["hyprctl", "monitors"]:
            return _completed(cmd, stdout=json.dumps(monitors))
        if cmd[:2] == ["hyprctl", "cursorpos"]:
            return _completed(cmd, stdout="2000, 100")
        raise AssertionError(f"unexpected command {cmd}")

    monkeypatch.setattr(linux, "_run", fake)
    assert linux._focused_monitor()["name"] == "B"


def test_focused_monitor_falls_back_to_first_when_cursorpos_also_fails(monkeypatch):
    monitors = [{"name": "A", "focused": False, "x": 0, "y": 0, "width": 100, "height": 100}]

    def fake(cmd, timeout=10):
        if cmd[:2] == ["hyprctl", "monitors"]:
            return _completed(cmd, stdout=json.dumps(monitors))
        return _completed(cmd, stderr="cursorpos broken", returncode=1)

    monkeypatch.setattr(linux, "_run", fake)
    assert linux._focused_monitor()["name"] == "A"


# -- _calibrate_ydotool_scale -------------------------------------------------


def test_calibrate_ydotool_scale_caches_and_invalidates_on_monitor_change(monkeypatch):
    state = {
        "monitor": {"name": "A", "focused": True, "x": 0, "y": 0, "width": 1000, "height": 1000},
        "cursor": "500, 500",  # ref (250,250) -> landed (500,500) => scale 2.0
    }
    calls = []

    def fake(cmd, timeout=10):
        calls.append(cmd)
        if cmd[:2] == ["hyprctl", "monitors"]:
            return _completed(cmd, stdout=json.dumps([state["monitor"]]))
        if cmd[:2] == ["hyprctl", "cursorpos"]:
            return _completed(cmd, stdout=state["cursor"])
        if cmd[:3] == ["ydotool", "mousemove", "-a"]:
            return _completed(cmd)
        raise AssertionError(cmd)

    monkeypatch.setattr(linux, "_run", fake)

    assert linux._calibrate_ydotool_scale() == (2.0, 2.0)
    calls_after_first = len(calls)

    # Same monitor again -> cache hit: still has to query the current
    # monitor once to compare against the cache key, but does NOT redo the
    # full calibration dance (no mousemove/cursorpos calls).
    assert linux._calibrate_ydotool_scale() == (2.0, 2.0)
    assert len(calls) == calls_after_first + 1
    assert calls[-1] == ["hyprctl", "monitors", "-j"]

    # Switch to a different monitor -> must invalidate and recalibrate.
    state["monitor"] = {"name": "B", "focused": True, "x": 0, "y": 0, "width": 2000, "height": 2000}
    state["cursor"] = "1500, 1500"  # ref (500,500) -> landed (1500,1500) => scale 3.0
    assert linux._calibrate_ydotool_scale() == (3.0, 3.0)
    assert len(calls) > calls_after_first
    assert linux._ydotool_scale_monitor == ("B", 2000, 2000)


# -- move_mouse ----------------------------------------------------------------


def test_move_mouse_uses_dispatch_when_available(monkeypatch):
    calls = _recording_run(monkeypatch)
    linux.move_mouse(100, 200)
    assert calls == [["hyprctl", "dispatch", "movecursor", "100 200"]]


def test_move_mouse_uses_the_lua_cursor_dispatcher_when_hyprland_asks_for_lua(monkeypatch):
    calls = []

    def fake(cmd, timeout=10):
        calls.append(cmd)
        if cmd[2] == "movecursor":  # what a Lua config answers to the plain syntax
            return _completed(cmd, stdout="error: [string \"return hl.dispatch(movecursor 100 200)\"]", returncode=7)
        return _completed(cmd, stdout="ok")

    monkeypatch.setattr(linux, "_run", fake)
    linux.move_mouse(100, 200)
    assert calls[1:] == [["hyprctl", "dispatch", "hl.dsp.cursor.move({x=100, y=200})"]]  # and no ydotool


_HYPRLAND_LUA_STUBS = Path("/usr/share/hypr/stubs/hl.meta.lua")


@pytest.mark.skipif(not _HYPRLAND_LUA_STUBS.exists(), reason="needs Hyprland's own list of Lua functions")
def test_every_lua_dispatcher_we_send_exists_in_hyprland():
    """`hl.dsp.movecursor` was sent for months and never existed: the call
    failed and the ydotool fallback hid it."""
    known, namespace = set(), None
    for line in _HYPRLAND_LUA_STUBS.read_text().splitlines():
        if header := re.match(r"---@class HL\.Dsp(\w*)Namespace", line):
            namespace = header[1].lower()
        elif namespace is not None and (field := re.match(r"---@field (\w+) ", line)):
            known.add(f"{namespace}.{field[1]}" if namespace else field[1])
        elif not line.startswith("---"):
            namespace = None
    sent = set(re.findall(r"hl\.dsp\.([a-z_]+(?:\.[a-z_]+)*)\(", Path(linux.__file__).read_text()))
    assert sent and known
    assert sent - known == set()


def test_move_mouse_falls_back_to_calibrated_ydotool_on_dispatch_failure(monkeypatch):
    monitor = {"name": "A", "focused": True, "x": 0, "y": 0, "width": 1000, "height": 1000}
    calls = []

    def fake(cmd, timeout=10):
        calls.append(cmd)
        if cmd[:3] == ["hyprctl", "dispatch", "movecursor"]:
            return _completed(cmd, stderr="command not found", returncode=1)
        if cmd[:2] == ["hyprctl", "monitors"]:
            return _completed(cmd, stdout=json.dumps([monitor]))
        if cmd[:2] == ["hyprctl", "cursorpos"]:
            return _completed(cmd, stdout="500, 500")  # ref (250,250) -> scale 2.0
        if cmd[:3] == ["ydotool", "mousemove", "-a"]:
            return _completed(cmd)
        raise AssertionError(cmd)

    monkeypatch.setattr(linux, "_run", fake)
    linux.move_mouse(100, 200)
    final_move = [c for c in calls if c[:3] == ["ydotool", "mousemove", "-a"]][-1]
    assert final_move == ["ydotool", "mousemove", "-a", "50", "100"]


def test_move_mouse_falls_back_on_timeout_too(monkeypatch):
    monitor = {"name": "A", "focused": True, "x": 0, "y": 0, "width": 1000, "height": 1000}

    def fake(cmd, timeout=10):
        if cmd[:3] == ["hyprctl", "dispatch", "movecursor"]:
            raise subprocess.TimeoutExpired(cmd, timeout)
        if cmd[:2] == ["hyprctl", "monitors"]:
            return _completed(cmd, stdout=json.dumps([monitor]))
        if cmd[:2] == ["hyprctl", "cursorpos"]:
            return _completed(cmd, stdout="250, 250")  # scale 1.0
        if cmd[:3] == ["ydotool", "mousemove", "-a"]:
            return _completed(cmd)
        raise AssertionError(cmd)

    monkeypatch.setattr(linux, "_run", fake)
    linux.move_mouse(10, 20)  # must not raise


# -- click / drag --------------------------------------------------------------


class _FakeVirtualPointer:
    """Records button()/axis() calls instead of touching a real Wayland
    socket -- the virtual-pointer-side equivalent of _recording_run()."""

    def __init__(self) -> None:
        self.calls: list[tuple] = []

    def button(self, name, pressed):
        self.calls.append(("button", name, pressed))

    def axis(self, vertical=0, horizontal=0):
        self.calls.append(("axis", vertical, horizontal))


def _force_virtual_pointer_unavailable(monkeypatch):
    """Simulate a compositor that doesn't advertise
    zwlr_virtual_pointer_manager_v1, so click/drag/scroll fall back to
    ydotool -- every test below that asserts on the ydotool fallback path
    uses this, so the assertion holds regardless of what real compositor
    (if any) happens to be running wherever the test suite executes."""

    def raise_unavailable():
        raise linux._wayland_input.ProtocolUnavailable("no compositor support (test)")

    monkeypatch.setattr(linux._wayland_input, "get_virtual_pointer", raise_unavailable)


def _use_fake_virtual_pointer(monkeypatch):
    fake = _FakeVirtualPointer()
    monkeypatch.setattr(linux._wayland_input, "get_virtual_pointer", lambda: fake)
    return fake


def test_click_uses_virtual_pointer_when_available(monkeypatch):
    fake = _use_fake_virtual_pointer(monkeypatch)
    calls = _recording_run(monkeypatch)
    linux.click("left", clicks=2)
    assert calls == []  # never fell back to ydotool
    assert fake.calls == [
        ("button", "left", True),
        ("button", "left", False),
        ("button", "left", True),
        ("button", "left", False),
    ]


def test_click_falls_back_to_ydotool_when_virtual_pointer_unavailable(monkeypatch):
    # Falls back to the same press/release pair drag() uses (_CLICK_DOWN_CODES
    # / _CLICK_UP_CODES), not the old single combined-code call -- click()
    # and drag() now share _press_button()/_release_button().
    _force_virtual_pointer_unavailable(monkeypatch)
    calls = _recording_run(monkeypatch)
    linux.click("left", clicks=3)
    assert calls == [
        ["ydotool", "click", linux._CLICK_DOWN_CODES["left"]],
        ["ydotool", "click", linux._CLICK_UP_CODES["left"]],
    ] * 3


def test_click_rejects_bad_button():
    with pytest.raises(ValueError):
        linux.click("nonsense")


def test_click_rejects_nonpositive_clicks():
    with pytest.raises(ValueError):
        linux.click("left", clicks=0)


def test_drag_uses_virtual_pointer_for_button_press_and_release(monkeypatch):
    fake = _use_fake_virtual_pointer(monkeypatch)
    _recording_run(monkeypatch)
    monkeypatch.setattr(linux.time, "sleep", lambda s: None)
    linux.drag(0, 0, 100, 100, steps=3)
    assert fake.calls[0] == ("button", "left", True)
    assert fake.calls[-1] == ("button", "left", False)


def test_drag_falls_back_to_ydotool_when_virtual_pointer_unavailable(monkeypatch):
    _force_virtual_pointer_unavailable(monkeypatch)
    calls = _recording_run(monkeypatch)
    monkeypatch.setattr(linux.time, "sleep", lambda s: None)
    linux.drag(0, 0, 100, 100, steps=3)
    # calls[0] is the initial move_mouse(x1, y1) (hyprctl movecursor), not
    # the button press -- drag() moves there before pressing down.
    ydotool_click_calls = [c for c in calls if c[0] == "ydotool"]
    assert ydotool_click_calls[0] == ["ydotool", "click", linux._CLICK_DOWN_CODES["left"]]
    assert ydotool_click_calls[-1] == ["ydotool", "click", linux._CLICK_UP_CODES["left"]]


def test_drag_releases_button_even_if_an_intermediate_move_raises(monkeypatch):
    _force_virtual_pointer_unavailable(monkeypatch)
    calls = _recording_run(monkeypatch)
    monkeypatch.setattr(linux.time, "sleep", lambda s: None)

    call_count = {"n": 0}
    real_move_mouse = linux.move_mouse

    def flaky_move_mouse(x, y):
        call_count["n"] += 1
        if call_count["n"] == 2:
            raise RuntimeError("boom")
        return real_move_mouse(x, y)

    monkeypatch.setattr(linux, "move_mouse", flaky_move_mouse)

    with pytest.raises(RuntimeError):
        linux.drag(0, 0, 100, 100, steps=5)

    assert any(c == ["ydotool", "click", linux._CLICK_DOWN_CODES["left"]] for c in calls)
    assert any(c == ["ydotool", "click", linux._CLICK_UP_CODES["left"]] for c in calls)


# -- scroll ---------------------------------------------------------------------


def test_scroll_zero_is_noop(monkeypatch):
    calls = _recording_run(monkeypatch)
    linux.scroll(0)
    assert calls == []


def test_scroll_vertical_uses_wlrctl_when_available(monkeypatch):
    monkeypatch.setattr(linux, "_HAS_WLRCTL", True)
    calls = _recording_run(monkeypatch)
    linux.scroll(2)
    assert calls == [["wlrctl", "pointer", "scroll", "-30", "0"]]


def test_scroll_horizontal_uses_wlrctl_when_available(monkeypatch):
    monkeypatch.setattr(linux, "_HAS_WLRCTL", True)
    calls = _recording_run(monkeypatch)
    linux.scroll(2, horizontal=True)
    assert calls == [["wlrctl", "pointer", "scroll", "0", "30"]]


def test_scroll_vertical_uses_virtual_pointer_when_wlrctl_unavailable(monkeypatch):
    monkeypatch.setattr(linux, "_HAS_WLRCTL", False)
    fake = _use_fake_virtual_pointer(monkeypatch)
    calls = _recording_run(monkeypatch)
    linux.scroll(2)
    assert calls == []
    assert fake.calls == [("axis", -30, 0)]


def test_scroll_horizontal_uses_virtual_pointer_when_wlrctl_unavailable(monkeypatch):
    monkeypatch.setattr(linux, "_HAS_WLRCTL", False)
    fake = _use_fake_virtual_pointer(monkeypatch)
    calls = _recording_run(monkeypatch)
    linux.scroll(2, horizontal=True)
    assert calls == []
    assert fake.calls == [("axis", 0, 30)]


def test_scroll_vertical_fallback_uses_pageupdown_keys(monkeypatch):
    monkeypatch.setattr(linux, "_HAS_WLRCTL", False)
    _force_virtual_pointer_unavailable(monkeypatch)
    calls = _recording_run(monkeypatch)
    linux.scroll(-2)
    key_code = linux._keycode("next")
    assert calls == [["ydotool", "key", f"{key_code}:1", f"{key_code}:0"]] * 2


def test_scroll_horizontal_fallback_uses_arrow_keys(monkeypatch):
    monkeypatch.setattr(linux, "_HAS_WLRCTL", False)
    _force_virtual_pointer_unavailable(monkeypatch)
    calls = _recording_run(monkeypatch)
    linux.scroll(-2, horizontal=True)
    key_code = linux._keycode("left")
    assert calls == [["ydotool", "key", f"{key_code}:1", f"{key_code}:0"]] * 2


# -- keyboard ---------------------------------------------------------------------


def test_focused_window_is_xwayland_reads_hyprctl_field(monkeypatch):
    calls = _recording_run(monkeypatch, stdout=json.dumps({"xwayland": True}))
    assert linux._focused_window_is_xwayland() is True
    assert calls == [["hyprctl", "activewindow", "-j"]]


def test_focused_window_is_xwayland_false_for_native_wayland_window(monkeypatch):
    _recording_run(monkeypatch, stdout=json.dumps({"xwayland": False}))
    assert linux._focused_window_is_xwayland() is False


def test_focused_window_is_xwayland_defaults_true_on_bad_json(monkeypatch):
    # Confirmed-correct ydotool must win over a path that can silently type
    # the wrong thing, so any detection failure defaults to "assume xwayland".
    _recording_run(monkeypatch, stdout="not json")
    assert linux._focused_window_is_xwayland() is True


def test_focused_window_is_xwayland_defaults_true_on_hyprctl_failure(monkeypatch):
    _recording_run(monkeypatch, returncode=1, stdout="", stderr="no active window")
    assert linux._focused_window_is_xwayland() is True


def test_type_text_skips_root_free_path_on_xwayland(monkeypatch):
    monkeypatch.setattr(linux, "_focused_window_is_xwayland", lambda: True)

    def fail(*args, **kwargs):
        raise AssertionError("root-free keyboard path must not be tried on xwayland")

    monkeypatch.setattr(linux._wayland_keyboard, "type_text", fail)
    calls = _recording_run(monkeypatch)
    linux.type_text("hello")
    assert calls == [["ydotool", "type", "--", "hello"]]


def test_type_text_uses_a_separator_so_a_leading_dash_is_not_parsed_as_a_flag(monkeypatch):
    # Regression test: confirmed live that `ydotool type -n` (no separator)
    # is swallowed as an invalid option and types nothing, while
    # `ydotool type -- -n` correctly types the literal string "-n".
    monkeypatch.setattr(linux, "_focused_window_is_xwayland", lambda: True)
    calls = _recording_run(monkeypatch)
    linux.type_text("-n")
    assert calls == [["ydotool", "type", "--", "-n"]]


def test_keycode_rejects_unknown_name():
    with pytest.raises(ValueError):
        linux._keycode("not_a_real_key")


def test_plus_keycode_is_usable_since_literal_plus_is_the_combo_separator():
    # '+' itself can't be a token in a "ctrl+..."-style combo string -- this
    # is the named workaround, see the comment on _KEYCODES["plus"].
    assert linux._keycode("plus") == 78


def test_key_down_sends_press_only(monkeypatch):
    monkeypatch.setattr(linux, "_focused_window_is_xwayland", lambda: True)
    calls = _recording_run(monkeypatch)
    linux.key_down(["ctrl"], "plus")
    ctrl, plus = linux._keycode("ctrl"), linux._keycode("plus")
    assert calls == [["ydotool", "key", f"{ctrl}:1", f"{plus}:1"]]


def test_key_up_sends_release_only_in_reverse_order(monkeypatch):
    monkeypatch.setattr(linux, "_focused_window_is_xwayland", lambda: True)
    calls = _recording_run(monkeypatch)
    linux.key_up(["ctrl"], "plus")
    ctrl, plus = linux._keycode("ctrl"), linux._keycode("plus")
    assert calls == [["ydotool", "key", f"{plus}:0", f"{ctrl}:0"]]


# -- clipboard ---------------------------------------------------------------------


def test_get_clipboard_returns_text(monkeypatch):
    monkeypatch.setattr(linux, "_run", lambda cmd, timeout=10: _completed(cmd, stdout="hello"))
    assert linux.get_clipboard() == "hello"


def test_get_clipboard_returns_empty_on_failure(monkeypatch):
    monkeypatch.setattr(linux, "_run", lambda cmd, timeout=10: _completed(cmd, stderr="no clipboard", returncode=1))
    assert linux.get_clipboard() == ""


def test_paste_text_uses_default_ctrl_v(monkeypatch):
    combo_calls = []
    monkeypatch.setattr(linux, "press_combo", lambda mods, target: combo_calls.append((mods, target)))
    monkeypatch.setattr(linux.subprocess, "run", lambda *a, **k: _completed(a))
    linux.paste_text("hello")
    assert combo_calls == [(["ctrl"], "v")]


def test_paste_text_uses_custom_shortcut(monkeypatch):
    combo_calls = []
    monkeypatch.setattr(linux, "press_combo", lambda mods, target: combo_calls.append((mods, target)))
    monkeypatch.setattr(linux.subprocess, "run", lambda *a, **k: _completed(a))
    linux.paste_text("hello", mods=["ctrl", "shift"], target="v")
    assert combo_calls == [(["ctrl", "shift"], "v")]


# -- screenshot ---------------------------------------------------------------------


def test_screenshot_window_uses_matching_client_geometry(monkeypatch):
    clients = [{"address": "0xabc", "at": [10, 20], "size": [300, 400]}]
    calls = []

    def fake(cmd, timeout=10):
        calls.append(cmd)
        if cmd[:2] == ["hyprctl", "clients"]:
            return _completed(cmd, stdout=json.dumps(clients))
        if cmd[0] == "grim":
            Path(cmd[-1]).write_bytes(b"\x89PNG\r\n")
            return _completed(cmd)
        raise AssertionError(cmd)

    monkeypatch.setattr(linux, "_run", fake)
    data = linux.screenshot(window="0xabc")
    assert data == b"\x89PNG\r\n"
    grim_call = next(c for c in calls if c[0] == "grim")
    assert grim_call[1:5] == ["-s", "1", "-g", "10,20 300x400"]


def test_screenshot_is_taken_in_logical_coordinates(monkeypatch):
    # Without -s 1 grim renders at the highest output scale, and a click aimed
    # from the picture lands somewhere else on a scaled display.
    calls = []

    def fake(cmd, timeout=10):
        calls.append(cmd)
        Path(cmd[-1]).write_bytes(b"x")
        return _completed(cmd)

    monkeypatch.setattr(linux, "_run", fake)
    linux.screenshot()
    assert calls[0][:-1] == ["grim", "-s", "1"]


def test_missing_hyprctl_says_which_desktops_work(monkeypatch):
    def missing(*args, **kwargs):
        raise FileNotFoundError(2, "No such file or directory", "hyprctl")

    monkeypatch.setattr(linux.subprocess, "run", missing)
    with pytest.raises(FileNotFoundError, match="GNOME is not supported"):
        linux.list_windows()
    assert linux._focused_window_is_xwayland() is True  # typing still works through ydotool


def test_screenshot_on_gnome_says_it_is_not_supported(monkeypatch):
    monkeypatch.setenv("XDG_CURRENT_DESKTOP", "ubuntu:GNOME")
    with pytest.raises(RuntimeError, match="GNOME is not supported"):
        linux.screenshot()


def test_screenshot_window_raises_for_unknown_address(monkeypatch):
    monkeypatch.setattr(
        linux, "_run", lambda cmd, timeout=10: _completed(cmd, stdout="[]") if cmd[:2] == ["hyprctl", "clients"] else (_ for _ in ()).throw(AssertionError(cmd))
    )
    with pytest.raises(ValueError):
        linux.screenshot(window="0xdoesnotexist")


def test_screenshot_region_calls_slurp_without_a_timeout(monkeypatch):
    calls = []

    def fake(cmd, timeout=10):
        calls.append((cmd, timeout))
        if cmd[0] == "slurp":
            return _completed(cmd, stdout="100,100 50x50")
        if cmd[0] == "grim":
            Path(cmd[-1]).write_bytes(b"x")
            return _completed(cmd)
        raise AssertionError(cmd)

    monkeypatch.setattr(linux, "_run", fake)
    linux.screenshot(region=True)
    slurp_call = next(c for c in calls if c[0][0] == "slurp")
    assert slurp_call[1] is None


# -- find_elements -------------------------------------------------------------------


def _atspi_client(address="0xabc", pid=1234, at=(100, 200)):
    return {"address": address, "pid": pid, "at": list(at)}


def test_find_elements_adds_the_windows_real_position_to_atspi_coordinates(monkeypatch):
    client = _atspi_client()
    atspi_stdout = json.dumps(
        {"found_app": True, "elements": [{"role": "button", "name": "OK", "at": [0, 146], "size": [296, 44]}]}
    )

    def fake(cmd, timeout=10):
        if cmd[:2] == ["hyprctl", "clients"]:
            return _completed(cmd, stdout=json.dumps([client]))
        if cmd[0] == "fake-python3":
            assert cmd[2] == linux._ATSPI_SCRIPT
            assert cmd[3:] == ["1234", "button", ""]
            return _completed(cmd, stdout=atspi_stdout)
        raise AssertionError(cmd)

    monkeypatch.setattr(linux, "_run", fake)
    monkeypatch.setattr(linux, "_find_system_python3", lambda: "fake-python3")
    result = json.loads(linux.find_elements("0xabc", role="button"))
    # client is at (100, 200); AT-SPI reported the button at window-relative (0, 146)
    assert result == [{"role": "button", "name": "OK", "at": [100, 346], "size": [296, 44]}]


def test_find_elements_raises_when_the_window_has_no_atspi_application(monkeypatch):
    client = _atspi_client()

    def fake(cmd, timeout=10):
        if cmd[:2] == ["hyprctl", "clients"]:
            return _completed(cmd, stdout=json.dumps([client]))
        if cmd[0] == "fake-python3":
            return _completed(cmd, stdout=json.dumps({"found_app": False, "elements": []}))
        raise AssertionError(cmd)

    monkeypatch.setattr(linux, "_run", fake)
    monkeypatch.setattr(linux, "_find_system_python3", lambda: "fake-python3")
    with pytest.raises(RuntimeError, match="no AT-SPI accessible application"):
        linux.find_elements("0xabc")


def test_find_elements_raises_a_clear_message_when_gi_is_missing(monkeypatch):
    client = _atspi_client()

    def fake(cmd, timeout=10):
        if cmd[:2] == ["hyprctl", "clients"]:
            return _completed(cmd, stdout=json.dumps([client]))
        if cmd[0] == "fake-python3":
            return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="ModuleNotFoundError: No module named 'gi'")
        raise AssertionError(cmd)

    monkeypatch.setattr(linux, "_run", fake)
    monkeypatch.setattr(linux, "_find_system_python3", lambda: "fake-python3")
    with pytest.raises(RuntimeError, match="AT-SPI accessibility bindings aren't installed"):
        linux.find_elements("0xabc")


def test_find_system_python3_raises_when_none_of_the_candidates_exist(monkeypatch):
    monkeypatch.setattr(linux, "_ATSPI_PYTHON_CANDIDATES", ("/no/such/python3",))
    with pytest.raises(RuntimeError, match="couldn't find a system python3"):
        linux._find_system_python3()


# -- Sway/Hyprland compositor detection --------------------------------------


def test_supports_cursor_query_is_the_opposite_of_sway_active():
    # Sway's IPC has no cursor-position query at all (see linux.py's
    # SUPPORTS_CURSOR_QUERY comment and _sway.py's module docstring) -- this
    # is a regression guard for the two staying in sync, not a test of
    # compositor detection itself (which test_linux_sway_dispatch.py's
    # fixture monkeypatches directly, since the real value is fixed for the
    # whole process the moment linux.py is imported).
    assert linux.SUPPORTS_CURSOR_QUERY == (not linux._SWAY_ACTIVE)
