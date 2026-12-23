"""Linux/Wayland (Hyprland) backend: grim/slurp, ydotool, hyprctl,
wl-clipboard.

All keyboard input (type_text, press_combo, and the scroll() fallback)
goes through ydotool, which injects raw evdev events via /dev/uinput --
not wtype, which was the original choice here but turned out to be
unreliable against XWayland clients (confirmed live: a Wine game and a
plain xterm both received *a* keystroke per call -- hyprctl confirmed
real focus, and wtype's own exit code was 0 -- but the wrong character,
including empty/control bytes, arrived instead of what was sent). ydotool
goes through the kernel uinput layer like a real keyboard device, so
XWayland and native Wayland clients see it identically; the same test
against both confirmed correct delivery. wtype's approach (a transient
xkb keymap uploaded per call via the virtual-keyboard Wayland protocol)
is the likely cause: XWayland appears not to always pick up each
transient keymap swap, so it decodes key events against a stale mapping.
mouse input (move_mouse/click) was already ydotool-based and unaffected.

Scroll prefers wlrctl (real wlr-virtual-pointer axis events) when it's
installed, and falls back to ydotool Page-Up/Page-Down keypresses when
it isn't -- see scroll() below.

Window-management dispatches (focus, workspace switching, move/resize,
close) try mainline Hyprland's plain-string `hyprctl dispatch` syntax
first. Some builds (observed: a Hyprland build customized via the
"caelestia" dotfiles) route `hyprctl dispatch` through a Lua interpreter
instead, breaking that syntax with an `hl.dispatch(...)` error. When that
specific error shows up, these functions retry with the equivalent
`hl.dsp.*` Lua call -- see _dispatch() below. This was reverse-engineered
against one such machine by reading its dotfiles' own Lua config
(hl.dsp.focus, hl.dsp.window.*) and live-testing each call; it is not
derived from any documented/stable API, so it may break on other
Lua-dispatch builds.
"""

import json
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

SUPPORTS_SCROLL = True
SUPPORTS_REGION_SCREENSHOT = True
SUPPORTS_WORKSPACES = True
SUPPORTS_FLOATING = True

_CLICK_CODES = {"left": "0xC0", "right": "0xC1", "middle": "0xC2"}
# ydotool click's byte is a bitmask: 0x40 = press, 0x80 = release, with the
# button index (0=left, 1=right, 2=middle) in the low bits -- _CLICK_CODES
# above is press|release (0xC0 + index) for a plain click; drag() needs the
# press and release halves separately so the button can stay held across
# intermediate mousemoves.
_CLICK_DOWN_CODES = {"left": "0x40", "right": "0x41", "middle": "0x42"}
_CLICK_UP_CODES = {"left": "0x80", "right": "0x81", "middle": "0x82"}
_HAS_WLRCTL = shutil.which("wlrctl") is not None
_LUA_DISPATCH_HINT = "hl.dispatch"

# Linux evdev keycodes (see /usr/include/linux/input-event-codes.h), keyed
# by lowercased xkbcommon-ish names -- the same vocabulary server.py's
# key()/press_combo() already use. ydotool's `key` subcommand only takes
# raw keycodes, not names, hence this table.
_KEYCODES = {
    "esc": 1, "escape": 1,
    "1": 2, "2": 3, "3": 4, "4": 5, "5": 6,
    "6": 7, "7": 8, "8": 9, "9": 10, "0": 11,
    "-": 12, "=": 13, "backspace": 14, "tab": 15,
    "q": 16, "w": 17, "e": 18, "r": 19, "t": 20,
    "y": 21, "u": 22, "i": 23, "o": 24, "p": 25,
    "[": 26, "]": 27, "return": 28, "enter": 28,
    "ctrl": 29,
    "a": 30, "s": 31, "d": 32, "f": 33, "g": 34,
    "h": 35, "j": 36, "k": 37, "l": 38,
    ";": 39, "'": 40, "`": 41,
    "shift": 42,
    "\\": 43,
    "z": 44, "x": 45, "c": 46, "v": 47, "b": 48, "n": 49, "m": 50,
    ",": 51, ".": 52, "/": 53,
    "alt": 56, "space": 57, "capslock": 58,
    "f1": 59, "f2": 60, "f3": 61, "f4": 62, "f5": 63,
    "f6": 64, "f7": 65, "f8": 66, "f9": 67, "f10": 68,
    "f11": 87, "f12": 88,
    "home": 102, "up": 103, "prior": 104, "pageup": 104,
    "left": 105, "right": 106,
    "end": 107, "down": 108, "next": 109, "pagedown": 109,
    "insert": 110, "delete": 111,
    "altgr": 100,
    "logo": 125, "super": 125,
}


def _keycode(name: str) -> int:
    key = name.lower()
    if key not in _KEYCODES:
        raise ValueError(f"unknown key name: {name!r}")
    return _KEYCODES[key]


def _run(cmd: list[str], timeout: int = 10) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)


def _require_ok(result: subprocess.CompletedProcess, action: str) -> None:
    if result.returncode != 0:
        raise RuntimeError(f"{action} failed: {result.stderr.strip() or result.stdout.strip()}")


def _lua_str(value: str) -> str:
    return "'" + value.replace("\\", "\\\\").replace("'", "\\'") + "'"


def _dispatch(mainline_args: list[str], lua_call: str, action: str) -> str:
    """Run a hyprctl dispatch, falling back to the Lua-dispatch syntax some
    builds require. See the module docstring for why this exists. The
    Lua-dispatch error shows up on stdout, not stderr, on at least one
    observed build, so both are checked."""
    result = _run(["hyprctl", "dispatch", *mainline_args])
    output = (result.stdout or "") + (result.stderr or "")
    if result.returncode != 0 and _LUA_DISPATCH_HINT in output:
        result = _run(["hyprctl", "dispatch", lua_call])
    _require_ok(result, action)
    return result.stdout.strip() or "ok"


def screenshot(region: bool = False) -> bytes:
    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as f:
        path = Path(f.name)
    try:
        cmd = ["grim"]
        if region:
            slurp_result = _run(["slurp"])
            _require_ok(slurp_result, "slurp region selection")
            cmd += ["-g", slurp_result.stdout.strip()]
        cmd.append(str(path))
        _require_ok(_run(cmd), "grim screenshot")
        return path.read_bytes()
    finally:
        path.unlink(missing_ok=True)


def list_windows() -> str:
    result = _run(["hyprctl", "clients", "-j"])
    _require_ok(result, "hyprctl clients")
    return result.stdout


def active_window() -> str:
    result = _run(["hyprctl", "activewindow", "-j"])
    _require_ok(result, "hyprctl activewindow")
    return result.stdout


def focus_window(address: str) -> str:
    return _dispatch(
        ["focuswindow", f"address:{address}"],
        f"hl.dsp.focus({{window={_lua_str('address:' + address)}}})",
        "hyprctl focuswindow",
    )


def switch_workspace(workspace: str) -> str:
    """Switch the active workspace. `workspace` can be a number ("3"), a
    relative move ("+1", "-1"), or a special-workspace name
    ("special:foo")."""
    lua_value = workspace if workspace.isdigit() else _lua_str(workspace)
    return _dispatch(
        ["workspace", workspace],
        f"hl.dsp.focus({{workspace={lua_value}}})",
        "hyprctl workspace",
    )


def set_window_workspace(address: str, workspace: str) -> str:
    """Move a window to a workspace without following it there. Use this
    to "minimize" (move to a special workspace, e.g. "special:minimized")
    and to restore it (move back to a normal workspace number)."""
    lua_value = workspace if workspace.isdigit() else _lua_str(workspace)
    return _dispatch(
        ["movetoworkspacesilent", f"{workspace},address:{address}"],
        f"hl.dsp.window.move({{workspace={lua_value}, window={_lua_str('address:' + address)}, follow=false}})",
        "hyprctl movetoworkspacesilent",
    )


def toggle_floating(address: str) -> str:
    """Toggle a window between tiled and floating. move_window/resize_window
    only have a visible effect while a window is floating."""
    return _dispatch(
        ["togglefloating", f"address:{address}"],
        f"hl.dsp.window.float({{window={_lua_str('address:' + address)}}})",
        "hyprctl togglefloating",
    )


def move_window(address: str, x: int, y: int) -> str:
    return _dispatch(
        ["movewindowpixel", f"exact {x} {y},address:{address}"],
        f"hl.dsp.window.move({{x={x}, y={y}, relative=false, window={_lua_str('address:' + address)}}})",
        "hyprctl movewindowpixel",
    )


def resize_window(address: str, width: int, height: int) -> str:
    return _dispatch(
        ["resizewindowpixel", f"exact {width} {height},address:{address}"],
        f"hl.dsp.window.resize({{x={width}, y={height}, window={_lua_str('address:' + address)}}})",
        "hyprctl resizewindowpixel",
    )


def close_window(address: str) -> str:
    return _dispatch(
        ["closewindow", f"address:{address}"],
        f"hl.dsp.window.close({{window={_lua_str('address:' + address)}}})",
        "hyprctl closewindow",
    )


_ydotool_scale: tuple[float, float] | None = None


def _focused_monitor() -> dict:
    result = _run(["hyprctl", "monitors", "-j"])
    _require_ok(result, "hyprctl monitors")
    monitors = json.loads(result.stdout)
    for monitor in monitors:
        if monitor.get("focused"):
            return monitor
    return monitors[0]


def _cursorpos() -> tuple[int, int]:
    result = _run(["hyprctl", "cursorpos"])
    _require_ok(result, "hyprctl cursorpos")
    x_str, y_str = result.stdout.strip().split(",")
    return int(x_str.strip()), int(y_str.strip())


def _calibrate_ydotool_scale() -> tuple[float, float]:
    """ydotool's `mousemove -a` absolute positioning has been observed, on
    this project's own dev machine and independently reported by other
    users, to not land 1:1 with real screen pixels -- e.g. asking for
    (400, 400) landed the cursor at (801, 801) here, a near-exact 2x
    inflation, apparently because ydotoold's virtual absolute device
    assumes a screen half the real resolution. The exact ratio isn't
    guaranteed to be 2 on every machine (and may not even be a clean
    constant), so rather than hardcode a guess, this calibrates once per
    process: move to a known reference point via the raw (uncorrected)
    ydotool call, read back where Hyprland's own cursorpos says the
    pointer actually landed, and cache the ratio to correct every future
    ydotool-based move. Only used when Hyprland's own movecursor dispatch
    isn't available (see move_mouse) -- that path doesn't need correction
    since it IS Hyprland's own authoritative cursor position.
    """
    global _ydotool_scale
    if _ydotool_scale is not None:
        return _ydotool_scale
    monitor = _focused_monitor()
    ref_x, ref_y = monitor["width"] // 4, monitor["height"] // 4
    _require_ok(
        _run(["ydotool", "mousemove", "-a", str(ref_x), str(ref_y)]),
        "ydotool mousemove (calibration)",
    )
    actual_x, actual_y = _cursorpos()
    scale_x = actual_x / ref_x if ref_x else 1.0
    scale_y = actual_y / ref_y if ref_y else 1.0
    _ydotool_scale = (scale_x, scale_y)
    return _ydotool_scale


def move_mouse(x: int, y: int) -> None:
    """Move the cursor to (x, y).

    Prefers Hyprland's own `movecursor` dispatcher over ydotool's raw-evdev
    absolute positioning: ydotool's `-a` mode is reported unreliable on
    Wayland by multiple independent sources (its own issue tracker, and a
    Hyprland issue describing a simulated absolute move landing the
    pointer somewhere the compositor's own click-hit-testing position
    doesn't match) -- in practice this shows up as clicks consistently
    landing somewhere other than where the screenshot shows, with no
    amount of coordinate adjustment fixing it, because the bug is in which
    position is authoritative, not in the number sent. Going through
    hyprctl keeps Hyprland's own cursor state as that single authority, so
    a later click() lands where the screenshot shows.

    Falls back to a self-calibrated ydotool call if the dispatch fails
    outright -- e.g. a non-Hyprland Wayland compositor, or (as seen on the
    machine this was developed on) a Hyprland build whose Lua dispatch
    wrapper doesn't expose a movecursor equivalent at all, in either
    syntax. See _calibrate_ydotool_scale for why that fallback is
    calibrated rather than passed through raw.

    Also falls back on subprocess.TimeoutExpired (not just RuntimeError):
    a hung `hyprctl dispatch` (e.g. a stuck compositor) raises that, not
    RuntimeError, and without catching it here the fallback would never
    engage for that failure mode.
    """
    try:
        _dispatch(["movecursor", f"{x} {y}"], f"hl.dsp.movecursor({{x={x}, y={y}}})", "hyprctl movecursor")
    except (RuntimeError, subprocess.TimeoutExpired):
        scale_x, scale_y = _calibrate_ydotool_scale()
        corrected_x = round(x / scale_x) if scale_x else x
        corrected_y = round(y / scale_y) if scale_y else y
        _require_ok(
            _run(["ydotool", "mousemove", "-a", str(corrected_x), str(corrected_y)]),
            "ydotool mousemove",
        )


def click(button: str = "left", double: bool = False) -> None:
    if button not in _CLICK_CODES:
        raise ValueError(f"button must be one of {list(_CLICK_CODES)}")
    clicks = 2 if double else 1
    for _ in range(clicks):
        _require_ok(_run(["ydotool", "click", _CLICK_CODES[button]]), "ydotool click")


def drag(x1: int, y1: int, x2: int, y2: int, button: str = "left", steps: int = 10) -> None:
    """Press `button` at (x1, y1), move in `steps` increments to (x2, y2),
    then release. The intermediate moves (not just a teleport) matter --
    many apps (drag-and-drop targets, sliders, canvases) only recognize a
    drag if they see the pointer actually travel, not jump."""
    if button not in _CLICK_DOWN_CODES:
        raise ValueError(f"button must be one of {list(_CLICK_DOWN_CODES)}")
    move_mouse(x1, y1)
    _require_ok(_run(["ydotool", "click", _CLICK_DOWN_CODES[button]]), "ydotool mousedown")
    try:
        steps = max(1, steps)
        for i in range(1, steps + 1):
            x = round(x1 + (x2 - x1) * i / steps)
            y = round(y1 + (y2 - y1) * i / steps)
            move_mouse(x, y)
            time.sleep(0.02)
    finally:
        # Always release, even if an intermediate move_mouse() raises --
        # otherwise the virtual button stays held down for the rest of the
        # process, breaking every click after this one.
        _require_ok(_run(["ydotool", "click", _CLICK_UP_CODES[button]]), "ydotool mouseup")


def type_text(text: str) -> None:
    _require_ok(_run(["ydotool", "type", text]), "ydotool type")


def paste_text(text: str) -> None:
    """Set the clipboard to `text` via wl-copy, then press ctrl+v. Faster
    and more reliable than type_text for long text or special characters,
    but requires the target field to accept paste (some password fields
    block it) and clobbers the user's existing clipboard contents.

    wl-copy daemonizes to keep serving the clipboard after it "exits", so
    its stdout/stderr must not be captured with a pipe -- a pipe stays open
    (inherited by the daemonized process) until the clipboard is
    overwritten, and subprocess.run() would hang waiting for EOF on it.
    """
    result = subprocess.run(
        ["wl-copy", "--", text], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10
    )
    if result.returncode != 0:
        raise RuntimeError("wl-copy failed")
    press_combo(["ctrl"], "v")


def press_combo(mods: list[str], target: str) -> None:
    """mods/target use xkbcommon-ish names: shift, ctrl, alt, logo, capslock, altgr."""
    mod_codes = [_keycode(m) for m in mods]
    target_code = _keycode(target)
    seq = [f"{c}:1" for c in mod_codes]
    seq += [f"{target_code}:1", f"{target_code}:0"]
    seq += [f"{c}:0" for c in reversed(mod_codes)]
    _require_ok(_run(["ydotool", "key", *seq]), "ydotool key combo")


def scroll(amount: int) -> None:
    """Positive scrolls up, negative scrolls down.

    Prefers wlrctl (sends a real axis event over wlr-virtual-pointer; not in
    official Arch repos, but on the AUR: `yay -S wlrctl`). The scroll-unit-
    to-"one wheel notch" scaling below (15 units/step) and the up/down sign
    convention are both best-effort and not independently verified against a
    real app -- if it scrolls the wrong way or too far/little, adjust here.

    Without wlrctl, falls back to Page-Up/Page-Down keypresses, which pages
    focused text/list/web content but isn't a real wheel event -- it won't
    do anything in an app that only reacts to scroll (e.g. some canvases),
    and it moves a full page per unit of `amount`, not a wheel notch.
    """
    if amount == 0:
        return
    if _HAS_WLRCTL:
        dy = -amount * 15
        _require_ok(_run(["wlrctl", "pointer", "scroll", str(dy), "0"]), "wlrctl pointer scroll")
        return
    key_code = _keycode("prior") if amount > 0 else _keycode("next")
    for _ in range(abs(amount)):
        _require_ok(
            _run(["ydotool", "key", f"{key_code}:1", f"{key_code}:0"]),
            "ydotool page-scroll fallback",
        )
