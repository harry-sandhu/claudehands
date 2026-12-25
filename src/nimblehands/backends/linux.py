"""Linux/Wayland backend: grim/slurp (Spectacle in place of grim on KDE),
ydotool, wl-clipboard, plus hyprctl (Hyprland), swaymsg (Sway), or KWin's
own scripting D-Bus interface (KDE) for window/workspace/cursor management,
whichever compositor is actually running -- detected once via
_SWAY_ACTIVE/_KDE_ACTIVE below and dispatched out to _sway.py/_kde.py for
the compositor-specific pieces, with every call to one clearly marked `if
_SWAY_ACTIVE:`/`if _KDE_ACTIVE:`. Hyprland is the far more thoroughly
tested target (this project's original one); Sway and KDE support were each
added and live-verified against a real nested session afterward -- see
STATUS.md for exactly what was confirmed on each, which differs more
between Hyprland/Sway and KDE than between Hyprland and Sway (KWin is not
wlroots-based, so several things that carried over unchanged from Hyprland
to Sway do not carry over to KDE at all -- see _kde.py's module docstring).

Keyboard input (type_text, press_combo, key_down, key_up) prefers a
root-free path -- _wayland_keyboard.py's direct zwp_virtual_keyboard_v1
client (no uinput, no daemon, no root) -- but only against native
Wayland windows, since XWayland clients were confirmed to decode it
incorrectly (see below). XWayland windows get Hyprland's `sendshortcut`
(_hypr_keys.py) where possible, and ydotool (/dev/uinput) otherwise.
_focused_window_is_xwayland() picks which path a given call uses, by
asking hyprctl which kind of surface currently has focus.

Earlier attempts at root-free keyboard input for XWayland were wtype
(the original choice here) and then this project's own
_wayland_keyboard.py, both of which speak the same
zwp_virtual_keyboard_v1 protocol. Both were confirmed live to produce
the wrong characters against XWayland clients: wtype against a Wine game
and a plain xterm (hyprctl confirmed real focus, wtype's own exit code
was 0, but empty/control/wrong bytes arrived instead of what was sent),
and _wayland_keyboard.py against a plain xterm with two different
upload strategies -- swapping a shared keymap in place on a long-lived
virtual-keyboard object, and uploading a brand-new keymap on a
brand-new virtual-keyboard object for every call. Both strategies
produced the exact same class of garbage (e.g. typing produced literal
PC101-row text like "\x1b1223453627890-" instead of the string sent),
which rules out a stale-keymap-swap bug as the cause and points at
something more fundamental: XWayland appears not to dynamically apply
*any* keymap uploaded via zwp_virtual_keyboard_v1 at all, regardless of
how or when it's uploaded, and instead decodes incoming key events
against its own independent, already-loaded X11 keymap. ydotool is
unaffected because it injects at the kernel evdev level, which
XWayland's keymap does stay in sync with, the same way a real
keyboard's hotplug does -- confirmed live, the same test strings
round-tripped correctly through ydotool against the same XWayland xterm.

Mouse buttons (click/drag) and scroll prefer a root-free path instead:
`click()`/`drag()` go through _wayland_input.py's direct
zwlr_virtual_pointer_v1 client (no uinput, no daemon, no root -- an
ordinary unprivileged Wayland client), falling back to ydotool only if
the compositor doesn't advertise that protocol. `scroll()` prefers wlrctl
(same protocol, via that external binary) when installed, then the same
_wayland_input.py client, then ydotool Page-Up/Page-Down keypresses as
the last resort -- see scroll() below. move_mouse() itself goes through
Hyprland's own `movecursor` dispatch (already root-free), not
_wayland_input.py -- see the comment above move_mouse() for why. Sway has
no such dispatcher, so there the virtual pointer places the cursor.

Window-management dispatches (focus, workspace switching, move/resize,
close) on Hyprland try mainline Hyprland's plain-string `hyprctl dispatch`
syntax first. Some builds (observed: a Hyprland build customized via the
"caelestia" dotfiles) route `hyprctl dispatch` through a Lua interpreter
instead, breaking that syntax with an `hl.dispatch(...)` error. When that
specific error shows up, these functions retry with the equivalent
`hl.dsp.*` Lua call -- see _dispatch() below. This was reverse-engineered
against one such machine by reading its dotfiles' own Lua config
(hl.dsp.focus, hl.dsp.window.*) and live-testing each call; it is not
derived from any documented/stable API, so it may break on other
Lua-dispatch builds. Sway has no equivalent quirk (one stable `swaymsg`
command syntax, confirmed against a real session) -- see _sway.py.
"""

import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

from . import _hypr_keys, _kde, _sway, _wayland_input, _wayland_keyboard
from ._common import waypoints

# Sway is detected, not assumed, by $SWAYSOCK being set -- swaymsg/sway
# itself set this for every real sway session, nested or not (confirmed
# live). $HYPRLAND_INSTANCE_SIGNATURE is checked first and wins if somehow
# both are set (shouldn't happen in practice), since Hyprland is this
# project's original, far-more-tested target and every function below has
# always defaulted to it. KDE is detected via the standard, documented
# $XDG_CURRENT_DESKTOP env var containing "KDE" -- unlike Sway's/Hyprland's
# own markers, this specific check could only be confirmed against the bare
# kwin_wayland compositor in this project's own nested test sandbox (no
# plasma-workspace session startup scripts were installed/tested there to
# confirm this exact env var is what a *full* real Plasma login session
# itself sets), though it is KDE's own long-documented convention. All of
# this is computed once at import time: a compositor doesn't change
# mid-process.
_SWAY_ACTIVE = bool(os.environ.get("SWAYSOCK")) and not os.environ.get("HYPRLAND_INSTANCE_SIGNATURE")
_KDE_ACTIVE = (
    "kde" in os.environ.get("XDG_CURRENT_DESKTOP", "").lower()
    and not _SWAY_ACTIVE
    and not os.environ.get("HYPRLAND_INSTANCE_SIGNATURE")
)

_HYPRLAND_ACTIVE = bool(os.environ.get("HYPRLAND_INSTANCE_SIGNATURE"))

SUPPORTS_SCROLL = True
SUPPORTS_REGION_SCREENSHOT = True
SUPPORTS_WORKSPACES = True
# KWin has no per-window tiled/floating distinction at all (confirmed live
# -- its windows are floating-by-default like Windows', with a separate,
# unrelated Plasma 6 "tiling zones" feature out of scope here), unlike
# Hyprland/Sway which both have a real toggle for this -- so there's
# nothing for toggle_floating() to do on KDE, and it isn't offered there.
SUPPORTS_FLOATING = not _KDE_ACTIVE
SUPPORTS_ACCESSIBILITY = True
# Sway's IPC has no way to read the pointer's current absolute position at
# all (confirmed by checking its complete message-type list against a real
# running session -- see _sway.py's module docstring), unlike Hyprland's own
# `hyprctl cursorpos` extension -- so get_mouse_position() can't be offered
# there. move_mouse() itself works on Sway through the virtual pointer. KDE sits in between: its
# `workspace.cursorPos` is read-only too (confirmed live, assigning to it
# raises a script error), but -- unlike Sway -- it CAN be read, confirmed
# live, so get_mouse_position() works there and move_mouse() gets the same
# self-calibrated-ydotool treatment Hyprland's own fallback uses, just
# reading the position back via _kde.cursor_pos() instead of `hyprctl
# cursorpos`. See _kde.py's module docstring for what's confirmed vs. not
# about the calibration round-trip specifically.
SUPPORTS_CURSOR_QUERY = not _SWAY_ACTIVE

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
    # '+' itself separates combo parts in key()/press_combo()'s input
    # syntax, so there's no way to name a literal '+' by typing the
    # character -- use "plus" instead (e.g. "ctrl+plus"). Maps to the
    # dedicated numpad-plus key (KEY_KPPLUS), the one evdev code that
    # unambiguously means "+" regardless of shift state.
    "plus": 78,
}


def _keycode(name: str) -> int:
    key = name.lower()
    if key not in _KEYCODES:
        raise ValueError(f"unknown key name: {name!r}")
    return _KEYCODES[key]


_UNSUPPORTED = "window management and screenshots work on Hyprland, Sway and KDE only; GNOME is not supported"


def _run(cmd: list[str], timeout: int | None = 10) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(cmd, check=False, capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError:
        if cmd[0] != "hyprctl":
            raise
        # Hyprland is the fallback, so a missing hyprctl usually means some other
        # desktop. Still a FileNotFoundError: callers treat it as "can't tell".
        raise FileNotFoundError(f"hyprctl not found: {_UNSUPPORTED}") from None


def _require_ok(result: subprocess.CompletedProcess, action: str) -> None:
    if result.returncode != 0:
        raise RuntimeError(f"{action} failed: {result.stderr.strip() or result.stdout.strip()}")


def _lua_str(value: str) -> str:
    """Quote `value` as a single-quoted Lua string literal. Escapes
    backslash/quote (the minimum needed for a valid literal) plus newline,
    carriage return, and NUL, since an unescaped literal newline in a
    single-quoted Lua string is a syntax error, not just a cosmetic issue
    -- and all of these go into a shell command, not just a Lua literal, so
    leaving them raw could also misdirect hyprctl's own argument parsing."""
    escaped = (
        value.replace("\\", "\\\\")
        .replace("'", "\\'")
        .replace("\n", "\\n")
        .replace("\r", "\\r")
        .replace("\0", "\\0")
    )
    return "'" + escaped + "'"


def _check_dispatch_arg(value: str, label: str) -> None:
    """Some mainline hyprctl dispatch calls below build a single argv
    string with a literal comma as hyprctl's own field separator (e.g.
    "exact 800 600,address:0x...") -- a comma inside `value` itself would
    silently corrupt that into a different, wrong dispatch call rather than
    erroring. Addresses normally come from hyprctl itself and workspace
    names are usually short identifiers, so this should rarely trigger,
    but it's cheap insurance against a crafted or surprising value."""
    if "," in value:
        raise ValueError(
            f"{label} may not contain a comma -- hyprctl's dispatch syntax "
            f"uses it as an argument separator, so this would silently "
            f"corrupt the dispatch call (got {value!r})"
        )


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


def _client_info(address: str) -> dict:
    """Look up a single window's current state by address -- used wherever
    a window's *live* state (geometry, workspace, fullscreen flag) needs to
    be read rather than assumed. Dispatches to _sway.py's/_kde.py's own
    lookup, each of which returns the same JSON key vocabulary as
    hyprctl's below, when Sway/KDE is the active compositor (see
    _SWAY_ACTIVE/_KDE_ACTIVE)."""
    if _SWAY_ACTIVE:
        return _sway.client_info(address)
    if _KDE_ACTIVE:
        return _kde.client_info(address)
    clients = json.loads(_run(["hyprctl", "clients", "-j"]).stdout)
    match = next((c for c in clients if c["address"] == address), None)
    if match is None:
        raise ValueError(f"no window with address {address!r}")
    return match


def screenshot(region: bool = False, window: str | None = None) -> bytes:
    """Capture the screen. `window`, if given, captures just that window's
    geometry (see _client_info()) instead of the whole output -- takes
    precedence over `region` if both are passed. KDE needs its own capture
    tool, see _kde.screenshot().

    The picture has one pixel per logical coordinate, the unit move_mouse()
    and window geometry use. Left to itself, grim renders at the highest
    output scale, so on a scaled display a click aimed from the picture
    landed somewhere else; `-s 1` turns that off."""
    if "gnome" in os.environ.get("XDG_CURRENT_DESKTOP", "").lower():
        raise RuntimeError(f"can't take a screenshot: {_UNSUPPORTED}")
    geometry = None
    if window is not None:
        match = _client_info(window)
        x, y = match["at"]
        w, h = match["size"]
        geometry = f"{x},{y} {w}x{h}"
    elif region:
        # No timeout: this blocks on a human interactively dragging out
        # a region on screen, which can take arbitrarily long -- the
        # usual 10s default would abort a slow selection outright.
        slurp_result = _run(["slurp"], timeout=None)
        _require_ok(slurp_result, "slurp region selection")
        geometry = slurp_result.stdout.strip()
    if _KDE_ACTIVE:
        return _kde.screenshot(geometry)
    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as f:
        path = Path(f.name)
    try:
        area = [] if geometry is None else ["-g", geometry]
        _require_ok(_run(["grim", "-s", "1", *area, str(path)]), "grim screenshot")
        return path.read_bytes()
    finally:
        path.unlink(missing_ok=True)


def list_windows() -> str:
    if _SWAY_ACTIVE:
        return _sway.list_windows()
    if _KDE_ACTIVE:
        return _kde.list_windows()
    result = _run(["hyprctl", "clients", "-j"])
    _require_ok(result, "hyprctl clients")
    return result.stdout


def active_window() -> str:
    if _SWAY_ACTIVE:
        return _sway.active_window()
    if _KDE_ACTIVE:
        return _kde.active_window()
    result = _run(["hyprctl", "activewindow", "-j"])
    _require_ok(result, "hyprctl activewindow")
    return result.stdout


def focus_window(address: str) -> str:
    if _SWAY_ACTIVE:
        return _sway.focus_window(address)
    if _KDE_ACTIVE:
        return _kde.focus_window(address)
    return _dispatch(
        ["focuswindow", f"address:{address}"],
        f"hl.dsp.focus({{window={_lua_str('address:' + address)}}})",
        "hyprctl focuswindow",
    )


def switch_workspace(workspace: str) -> str:
    """Switch the active workspace. `workspace` can be a number ("3"), a
    relative move ("+1", "-1"), or a special-workspace name
    ("special:foo") on Hyprland; on Sway, a number or name (Sway has no
    "special workspace" concept -- see minimize_window()/restore_window()
    below for Sway's own native equivalent); on KDE, a desktop's own
    number or name, matched against workspace.desktops (KDE's own
    "virtual desktop" concept, distinct from Sway's scratchpad or
    Hyprland's special workspaces -- see _kde.py)."""
    if _SWAY_ACTIVE:
        return _sway.switch_workspace(workspace)
    if _KDE_ACTIVE:
        return _kde.switch_workspace(workspace)
    lua_value = workspace if workspace.isdigit() else _lua_str(workspace)
    return _dispatch(
        ["workspace", workspace],
        f"hl.dsp.focus({{workspace={lua_value}}})",
        "hyprctl workspace",
    )


def set_window_workspace(address: str, workspace: str) -> str:
    """Move a window to a workspace without following it there. On
    Hyprland, use this to "minimize" (move to a special workspace, e.g.
    "special:minimized") and to restore it (move back to a normal
    workspace number) -- on Sway, minimize_window()/restore_window() use
    Sway's own native scratchpad instead, not this function; on KDE,
    minimize_window()/restore_window() use KWin's own native `minimized`
    property instead, also not this function -- this one still works on
    KDE for moving a window to a different virtual desktop without
    switching to it (confirmed live independent of workspace.currentDesktop)."""
    if _SWAY_ACTIVE:
        return _sway.set_window_workspace(address, workspace)
    if _KDE_ACTIVE:
        return _kde.set_window_workspace(address, workspace)
    _check_dispatch_arg(workspace, "workspace")
    _check_dispatch_arg(address, "address")
    lua_value = workspace if workspace.isdigit() else _lua_str(workspace)
    return _dispatch(
        ["movetoworkspacesilent", f"{workspace},address:{address}"],
        f"hl.dsp.window.move({{workspace={lua_value}, window={_lua_str('address:' + address)}, follow=false}})",
        "hyprctl movetoworkspacesilent",
    )


def toggle_floating(address: str) -> str:
    """Toggle a window between tiled and floating. move_window/resize_window
    only have a visible effect while a window is floating.

    Not available on KDE: KWin has no per-window tiled/floating state at
    all (confirmed live -- windows are floating-by-default, like Windows',
    with a separate, unrelated Plasma 6 tiling-zones feature out of scope
    here). server.py's SUPPORTS_FLOATING check should keep this from ever
    being registered as a tool on KDE in the first place; this is the
    direct-call safety net, matching get_mouse_position()'s equivalent for
    Sway above."""
    if _KDE_ACTIVE:
        raise RuntimeError(
            "toggle_floating() is unsupported on KDE: KWin has no per-window "
            "tiled/floating state to toggle, unlike Hyprland/Sway."
        )
    if _SWAY_ACTIVE:
        return _sway.toggle_floating(address)
    return _dispatch(
        ["togglefloating", f"address:{address}"],
        f"hl.dsp.window.float({{window={_lua_str('address:' + address)}}})",
        "hyprctl togglefloating",
    )


_TILED_NO_EFFECT_NOTE = (
    "dispatched, but this window is tiled so it has no visible effect on "
    "Hyprland -- call toggle_floating() first"
)


def move_window(address: str, x: int, y: int) -> str:
    if _SWAY_ACTIVE:
        return _sway.move_window(address, x, y)
    if _KDE_ACTIVE:
        return _kde.move_window(address, x, y)
    _check_dispatch_arg(address, "address")
    is_floating = _client_info(address).get("floating", True)
    result = _dispatch(
        ["movewindowpixel", f"exact {x} {y},address:{address}"],
        f"hl.dsp.window.move({{x={x}, y={y}, relative=false, window={_lua_str('address:' + address)}}})",
        "hyprctl movewindowpixel",
    )
    return result if is_floating else _TILED_NO_EFFECT_NOTE


def resize_window(address: str, width: int, height: int) -> str:
    if _SWAY_ACTIVE:
        return _sway.resize_window(address, width, height)
    if _KDE_ACTIVE:
        return _kde.resize_window(address, width, height)
    _check_dispatch_arg(address, "address")
    is_floating = _client_info(address).get("floating", True)
    result = _dispatch(
        ["resizewindowpixel", f"exact {width} {height},address:{address}"],
        f"hl.dsp.window.resize({{x={width}, y={height}, window={_lua_str('address:' + address)}}})",
        "hyprctl resizewindowpixel",
    )
    return result if is_floating else _TILED_NO_EFFECT_NOTE


def close_window(address: str) -> str:
    if _SWAY_ACTIVE:
        return _sway.close_window(address)
    if _KDE_ACTIVE:
        return _kde.close_window(address)
    return _dispatch(
        ["closewindow", f"address:{address}"],
        f"hl.dsp.window.close({{window={_lua_str('address:' + address)}}})",
        "hyprctl closewindow",
    )


def list_workspaces() -> str:
    if _SWAY_ACTIVE:
        return _sway.list_workspaces()
    if _KDE_ACTIVE:
        return _kde.list_workspaces()
    result = _run(["hyprctl", "workspaces", "-j"])
    _require_ok(result, "hyprctl workspaces")
    return result.stdout


def minimize_window(address: str) -> str:
    """Move a window out of sight. On Hyprland (no native minimize concept)
    this is the standard special-workspace workaround; on Sway, this uses
    Sway's own native scratchpad instead, confirmed live to be a purpose-
    built primitive for exactly this rather than a repurposed workaround;
    on KDE, KWin's own native `minimized` boolean property, also confirmed
    live to be a first-class state there, not a repurposed mechanism.
    Use restore_window() to bring it back either way."""
    if _SWAY_ACTIVE:
        return _sway.minimize_window(address)
    if _KDE_ACTIVE:
        return _kde.minimize_window(address)
    return set_window_workspace(address, "special:minimized")


def restore_window(address: str) -> str:
    """Undo minimize_window() and/or maximize_window(). Minimized and
    maximized are independent states (a window can be either, both, or
    neither), so this checks the window's actual current state rather than
    assuming which one applies: if it's minimized, un-minimizes it; if it's
    fullscreened, toggles that back off. An earlier version of this
    function only handled the minimize case, so calling it after
    maximize_window() silently left the window stuck maximized -- fixed
    here by actually checking "fullscreen" in the window's own state
    instead of assuming "move workspace"/"scratchpad show" always undoes
    whatever state the window is in."""
    if _SWAY_ACTIVE:
        return _sway.restore_window(address)
    if _KDE_ACTIVE:
        return _kde.restore_window(address)
    client = _client_info(address)
    result = "ok"
    if client.get("workspace", {}).get("type") == "special":
        workspace_id = _focused_monitor()["activeWorkspace"]["id"]
        result = set_window_workspace(address, str(workspace_id))
    if client.get("fullscreen", 0) != 0:
        focus_window(address)
        result = _dispatch(
            ["fullscreen", "1"],
            "hl.dsp.window.fullscreen({mode=1})",
            "hyprctl fullscreen",
        )
    return result


def maximize_window(address: str) -> str:
    """Maximize a window (Hyprland's `fullscreen` dispatch, mode 1 --
    "maximize", as distinct from mode 2's true fullscreen). Verified live:
    toggles `fullscreen` in `hyprctl activewindow -j` on the focused
    window on this machine's Lua-dispatch build.

    Unlike Windows' SW_MAXIMIZE (idempotent -- maximizing an already-
    maximized window is a no-op), this Hyprland dispatch TOGGLES: calling
    it twice un-maximizes. Call restore_window() (which checks the
    window's real fullscreen state rather than assuming) or this function
    again to undo, not a second maximize_window() expecting it to stay
    maximized. Sway's own `fullscreen enable` and KDE's own `setMaximize`
    (used instead of this when _SWAY_ACTIVE/_KDE_ACTIVE) do not have this
    quirk -- confirmed live on both, calling either twice in a row stays
    maximized rather than toggling back off, so each matches Windows'
    idempotent semantics directly.
    """
    if _SWAY_ACTIVE:
        return _sway.maximize_window(address)
    if _KDE_ACTIVE:
        return _kde.maximize_window(address)
    focus_window(address)
    return _dispatch(
        ["fullscreen", "1"],
        "hl.dsp.window.fullscreen({mode=1})",
        "hyprctl fullscreen",
    )


_ydotool_scale: tuple[float, float] | None = None
_ydotool_scale_monitor: tuple[str, int, int] | None = None

_CURSORPOS_RE = re.compile(r"(-?\d+)\s*,\s*(-?\d+)")


def _focused_monitor() -> dict:
    result = _run(["hyprctl", "monitors", "-j"])
    _require_ok(result, "hyprctl monitors")
    monitors = json.loads(result.stdout)
    for monitor in monitors:
        if monitor.get("focused"):
            return monitor
    # No monitor reported itself focused (seen transiently on some
    # compositor states) -- next best guess is whichever monitor's bounds
    # currently contain the cursor, rather than blindly assuming
    # monitors[0], which is wrong on a multi-monitor setup whenever the
    # first-listed monitor isn't the one actually in use.
    try:
        cursor_x, cursor_y = _cursorpos()
        for monitor in monitors:
            mx, my = monitor.get("x", 0), monitor.get("y", 0)
            mw, mh = monitor.get("width", 0), monitor.get("height", 0)
            if mx <= cursor_x < mx + mw and my <= cursor_y < my + mh:
                return monitor
    except (RuntimeError, subprocess.TimeoutExpired, ValueError):
        pass
    if not monitors:
        raise RuntimeError("hyprctl reports no monitors at all")
    return monitors[0]


def _cursorpos() -> tuple[int, int]:
    result = _run(["hyprctl", "cursorpos"])
    _require_ok(result, "hyprctl cursorpos")
    match = _CURSORPOS_RE.search(result.stdout)
    if not match:
        raise RuntimeError(f"unexpected hyprctl cursorpos output: {result.stdout!r}")
    return int(match.group(1)), int(match.group(2))


def _calibrate_ydotool_scale() -> tuple[float, float]:
    """ydotool's `mousemove -a` absolute positioning has been observed, on
    this project's own dev machine and independently reported by other
    users, to not land 1:1 with real screen pixels -- e.g. asking for
    (400, 400) landed the cursor at (801, 801) here, a near-exact 2x
    inflation, apparently because ydotoold's virtual absolute device
    assumes a screen half the real resolution. The exact ratio isn't
    guaranteed to be 2 on every machine (and may not even be a clean
    constant), so rather than hardcode a guess, this calibrates once per
    distinct monitor configuration: move to a known reference point via the
    raw (uncorrected) ydotool call, read back where Hyprland's own
    cursorpos says the pointer actually landed, and cache the ratio to
    correct every future ydotool-based move. The cache is keyed on the
    focused monitor's name and resolution, so a monitor swap or a
    resolution change mid-session invalidates it and triggers a fresh
    calibration instead of silently reusing a now-wrong ratio. Only used
    when Hyprland's own movecursor dispatch isn't available (see
    move_mouse) -- that path doesn't need correction since it IS
    Hyprland's own authoritative cursor position.
    """
    global _ydotool_scale, _ydotool_scale_monitor
    monitor = _focused_monitor()
    monitor_key = (monitor.get("name", ""), monitor["width"], monitor["height"])
    if _ydotool_scale is not None and _ydotool_scale_monitor == monitor_key:
        return _ydotool_scale
    ref_x, ref_y = monitor["width"] // 4, monitor["height"] // 4
    _require_ok(
        _run(["ydotool", "mousemove", "-a", str(ref_x), str(ref_y)]),
        "ydotool mousemove (calibration)",
    )
    actual_x, actual_y = _cursorpos()
    scale_x = actual_x / ref_x if ref_x else 1.0
    scale_y = actual_y / ref_y if ref_y else 1.0
    _ydotool_scale = (scale_x, scale_y)
    _ydotool_scale_monitor = monitor_key
    return _ydotool_scale


def get_mouse_position() -> tuple[int, int]:
    if _SWAY_ACTIVE:
        # Sway's IPC has no cursor-position query at all -- confirmed by
        # checking its complete message-type list (`man 7 sway-ipc`) and a
        # real get_seats reply against a running session, neither of which
        # carries pointer coordinates. server.py's SUPPORTS_CURSOR_QUERY
        # check should keep this from ever being registered as a tool on
        # Sway in the first place; this is the direct-call safety net.
        raise RuntimeError(
            "get_mouse_position() is unsupported on Sway: its IPC has no "
            "way to read the pointer's current position, unlike "
            "Hyprland's own `hyprctl cursorpos` extension."
        )
    if _KDE_ACTIVE:
        # KDE sits in between Hyprland and Sway here: KWin's own
        # `workspace.cursorPos` IS readable (confirmed live), unlike
        # Sway's complete lack of one -- see _kde.py's module docstring.
        return _kde.cursor_pos()
    return _cursorpos()


def move_mouse(x: int, y: int) -> None:
    """Move the cursor to (x, y).

    Prefers Hyprland's own `movecursor` dispatcher (`hl.dsp.cursor.move` on a
    Lua config) over ydotool's raw-evdev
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
    outright -- e.g. a Hyprland build whose Lua dispatch wrapper doesn't
    expose a movecursor equivalent at all, in either syntax. See
    _calibrate_ydotool_scale for why that fallback is calibrated rather
    than passed through raw.

    Also falls back on subprocess.TimeoutExpired (not just RuntimeError):
    a hung `hyprctl dispatch` (e.g. a stuck compositor) raises that, not
    RuntimeError, and without catching it here the fallback would never
    engage for that failure mode.

    On Sway, skips hyprctl entirely (it may not even be installed there)
    and places the root-free virtual pointer, see _move_mouse_sway().
    """
    if _SWAY_ACTIVE:
        _move_mouse_sway(x, y)
        return
    if _KDE_ACTIVE:
        _kde.move_mouse(x, y)
        return
    try:
        _dispatch(["movecursor", f"{x} {y}"], f"hl.dsp.cursor.move({{x={x}, y={y}}})", "hyprctl movecursor")
    except (RuntimeError, subprocess.TimeoutExpired):
        scale_x, scale_y = _calibrate_ydotool_scale()
        corrected_x = round(x / scale_x) if scale_x else x
        corrected_y = round(y / scale_y) if scale_y else y
        _require_ok(
            _run(["ydotool", "mousemove", "-a", str(corrected_x), str(corrected_y)]),
            "ydotool mousemove",
        )


def _move_mouse_sway(x: int, y: int) -> None:
    """Place the pointer with the root-free virtual pointer, which takes a
    position within the box around all outputs. ydotool is the fallback."""
    try:
        left, top, width, height = _sway.layout_box()
        _wayland_input.get_virtual_pointer().motion_absolute(
            min(max(x - left, 0), width - 1), min(max(y - top, 0), height - 1), width, height
        )
        return
    except _wayland_input.ProtocolUnavailable:
        pass
    except OSError:
        _wayland_input.reset()
    _sway.move_mouse_uncalibrated(x, y)


def _press_button(button: str) -> bool:
    """Press `button` down, preferring the root-free Wayland virtual-pointer
    protocol (see _wayland_input.py) over ydotool. Returns True if the
    virtual-pointer path was used, so the matching release call knows
    which mechanism has to finish the press -- a plain click always
    presses and releases through the same path; mixing them for one button
    press would risk a stuck virtual button."""
    try:
        _wayland_input.get_virtual_pointer().button(button, True)
        return True
    except _wayland_input.ProtocolUnavailable:
        pass
    except OSError:
        _wayland_input.reset()
    _require_ok(_run(["ydotool", "click", _CLICK_DOWN_CODES[button]]), "ydotool mousedown")
    return False


def _release_button(button: str, via_virtual_pointer: bool) -> None:
    if via_virtual_pointer:
        _wayland_input.get_virtual_pointer().button(button, False)
        return
    _require_ok(_run(["ydotool", "click", _CLICK_UP_CODES[button]]), "ydotool mouseup")


def click(button: str = "left", clicks: int = 1) -> None:
    if button not in _CLICK_CODES:
        raise ValueError(f"button must be one of {list(_CLICK_CODES)}")
    if clicks < 1:
        raise ValueError("clicks must be >= 1")
    for _ in range(clicks):
        via_virtual_pointer = _press_button(button)
        _release_button(button, via_virtual_pointer)


def drag(x1: int, y1: int, x2: int, y2: int, button: str = "left", steps: int = 10) -> None:
    """Press `button` at (x1, y1), move in `steps` increments to (x2, y2),
    then release. The intermediate moves (not just a teleport) matter --
    many apps (drag-and-drop targets, sliders, canvases) only recognize a
    drag if they see the pointer actually travel, not jump."""
    if button not in _CLICK_DOWN_CODES:
        raise ValueError(f"button must be one of {list(_CLICK_DOWN_CODES)}")
    move_mouse(x1, y1)
    via_virtual_pointer = _press_button(button)
    try:
        for x, y in waypoints(x1, y1, x2, y2, steps):
            move_mouse(x, y)
            time.sleep(0.02)
    finally:
        # Always release, even if an intermediate move_mouse() raises --
        # otherwise the virtual button stays held down for the rest of the
        # process, breaking every click after this one.
        _release_button(button, via_virtual_pointer)


def _focused_window_is_xwayland() -> bool:
    """True if the currently focused window is an XWayland surface, or if
    that can't be determined. The root-free virtual-keyboard path
    (_wayland_keyboard.py) only works correctly against native Wayland
    clients -- confirmed live, by typing into a real xterm (XWayland) and
    a real zenity dialog (native Wayland) and reading back what each
    actually received. XWayland does not dynamically pick up a keymap
    uploaded via zwp_virtual_keyboard_v1: it decodes incoming key events
    against its own independent, non-reloading X11 keymap instead, so
    every typed character comes out as whatever that default layout
    happens to assign to the same raw keycode (observed: typing produced
    PC101-row garbage like "\\x1b1223453627890-" instead of the intended
    text). This reproduced identically whether the keymap was swapped in
    place on a long-lived virtual-keyboard object or uploaded fresh on a
    brand-new one per call, ruling out a simple stale-object bug and
    pointing at XWayland's own keymap handling as the real limit.
    ydotool (/dev/uinput) is unaffected, since it injects at the kernel
    evdev level, which XWayland's keymap does stay in sync with the same
    way a real keyboard's hotplug does. Defaulting to True (xwayland) on
    any detection failure picks the always-correct ydotool path over a
    path that can silently type the wrong thing.

    On Sway, dispatches to _sway.py's own check instead of calling hyprctl
    directly -- hyprctl isn't installed on a Sway-only machine at all, and
    without this branch every call here would silently fall into the
    `except OSError` below and always default to True, meaning the
    root-free keyboard path (confirmed live to work correctly on Sway
    too, same as Hyprland) would never actually get used there."""
    if _SWAY_ACTIVE:
        return _sway.focused_window_is_xwayland()
    if _KDE_ACTIVE:
        return _kde.focused_window_is_xwayland()
    try:
        result = _run(["hyprctl", "activewindow", "-j"])
        if result.returncode != 0:
            return True
        return bool(json.loads(result.stdout).get("xwayland", True))
    except (OSError, ValueError):
        return True


def type_text(text: str) -> None:
    if _focused_window_is_xwayland():
        if not (_HYPRLAND_ACTIVE and _hypr_keys.type_text(text)):
            _require_ok(_run(["ydotool", "type", "--", text]), "ydotool type")
        return
    try:
        _wayland_keyboard.type_text(text)
        return
    except _wayland_keyboard.ProtocolUnavailable:
        pass
    except OSError:
        _wayland_keyboard.reset()
    # "--" ends option parsing, same as the wl-copy call in paste_text --
    # without it, text starting with "-" (e.g. "-n") is parsed as a
    # ydotool flag instead of typed literally: confirmed live, `ydotool
    # type -n` prints ydotool's own usage text and types nothing, while
    # `ydotool type -- -n` correctly types the literal string "-n".
    _require_ok(_run(["ydotool", "type", "--", text]), "ydotool type")


def paste_text(text: str, mods: list[str] | None = None, target: str = "v") -> None:
    """Set the clipboard to `text`, then press the paste shortcut (default
    ctrl+v). Faster and more reliable than type_text for long text or
    special characters, but requires the target field to accept paste
    (some password fields block it) and clobbers the user's existing
    clipboard contents.

    `mods`/`target` override the paste shortcut itself -- e.g. some
    terminal emulators use ctrl+shift+v instead of ctrl+v, since ctrl+v
    already means something else there (pass mods=["ctrl", "shift"]).

    wl-copy daemonizes to keep serving the clipboard after it "exits", so
    its stdout/stderr must not be captured with a pipe -- a pipe stays open
    (inherited by the daemonized process) until the clipboard is
    overwritten, and subprocess.run() would hang waiting for EOF on it.
    """
    mods = ["ctrl"] if mods is None else mods
    result = subprocess.run(
        ["wl-copy", "--", text],
        check=False,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=10,
    )
    if result.returncode != 0:
        raise RuntimeError("wl-copy failed")
    press_combo(mods, target)


def press_combo(mods: list[str], target: str) -> None:
    """mods/target use xkbcommon-ish names: shift, ctrl, alt, logo, capslock, altgr."""
    if not _focused_window_is_xwayland():
        try:
            _wayland_keyboard.press_combo(mods, target)
            return
        except _wayland_keyboard.ProtocolUnavailable:
            pass
        except OSError:
            _wayland_keyboard.reset()
    elif _HYPRLAND_ACTIVE and _hypr_keys.press_combo(mods, target):
        return
    mod_codes = [_keycode(m) for m in mods]
    target_code = _keycode(target)
    seq = [f"{c}:1" for c in mod_codes]
    seq += [f"{target_code}:1", f"{target_code}:0"]
    seq += [f"{c}:0" for c in reversed(mod_codes)]
    _require_ok(_run(["ydotool", "key", *seq]), "ydotool key combo")


def key_down(mods: list[str], target: str) -> None:
    """Press `target` (and hold `mods`) down without releasing. Pair with
    key_up() using the same arguments to release. For holding a key across
    other actions -- e.g. holding an arrow key while taking a screenshot to
    capture continuous/held-key-driven behavior (this is exactly what an
    earlier manual workaround via raw shell ydotool calls was for, before
    this pair of tools existed).

    key_down()/key_up() are independent top-level calls, not a single
    held connection, so there's one narrow edge case worth knowing about:
    if the root-free path handles key_down() but then a transient error
    forces key_up() onto the ydotool fallback (or vice versa), the key
    could end up released through a different virtual input device than
    the one that pressed it. In practice this needs a socket failure to
    land in the brief window between the two calls, and the root-free
    path's own "unavailable" state is cached process-wide after the first
    failure, so both calls almost always agree. Not engineered around
    further here; see _wayland_keyboard.py and STATUS.md."""
    if not _focused_window_is_xwayland():
        try:
            _wayland_keyboard.key_down(mods, target)
            return
        except _wayland_keyboard.ProtocolUnavailable:
            pass
        except OSError:
            _wayland_keyboard.reset()
    mod_codes = [_keycode(m) for m in mods]
    target_code = _keycode(target)
    seq = [f"{c}:1" for c in mod_codes] + [f"{target_code}:1"]
    _require_ok(_run(["ydotool", "key", *seq]), "ydotool key down")


def key_up(mods: list[str], target: str) -> None:
    """Release a key/combo previously held with key_down(). Pass the same
    mods/target. See key_down()'s docstring for the one edge case around
    mixing mechanisms between a key_down()/key_up() pair."""
    if not _focused_window_is_xwayland():
        try:
            _wayland_keyboard.key_up(mods, target)
            return
        except _wayland_keyboard.ProtocolUnavailable:
            pass
        except OSError:
            _wayland_keyboard.reset()
    mod_codes = [_keycode(m) for m in mods]
    target_code = _keycode(target)
    seq = [f"{target_code}:0"] + [f"{c}:0" for c in reversed(mod_codes)]
    _require_ok(_run(["ydotool", "key", *seq]), "ydotool key up")


def get_clipboard() -> str:
    """Read the current clipboard contents as text. Returns an empty
    string if the clipboard is empty (wl-paste exits non-zero in that
    case, which would otherwise look like a real error)."""
    result = _run(["wl-paste", "--no-newline"])
    if result.returncode != 0:
        return ""
    return result.stdout


def scroll(amount: int, horizontal: bool = False) -> None:
    """Positive scrolls up (or right, if horizontal), negative scrolls down
    (or left). Scrolls wherever the mouse cursor currently is -- move_mouse
    first to target a specific scrollable area.

    Prefers wlrctl (sends a real axis event over wlr-virtual-pointer; not in
    official Arch repos, but on the AUR: `yay -S wlrctl`), then this
    project's own root-free virtual-pointer client (_wayland_input.py,
    same protocol, no wlrctl binary needed) if wlrctl isn't installed. The
    scroll-unit-to-"one wheel notch" scaling below (15 units/step) and the
    up/down sign convention are both best-effort and not independently
    verified against a real app -- if it scrolls the wrong way or too
    far/little, adjust here. Both paths use the same scaling/sign, so a
    fix needs to move to both calls below if `_HAS_WLRCTL` differs between
    machines.

    Only without either falls back to Page-Up/Page-Down keypresses
    (vertical) or Left/Right arrow keypresses (horizontal) -- neither is a
    real wheel event, so this won't do anything in an app that only reacts
    to actual scroll input (e.g. some canvases), and it moves a full
    page/character per unit of `amount`, not a wheel notch.
    """
    if amount == 0:
        return
    if horizontal:
        if _HAS_WLRCTL:
            dx = amount * 15
            _require_ok(
                _run(["wlrctl", "pointer", "scroll", "0", str(dx)]),
                "wlrctl pointer scroll (horizontal)",
            )
            return
        if _virtual_pointer_axis(horizontal=amount * 15):
            return
        key_code = _keycode("right") if amount > 0 else _keycode("left")
        for _ in range(abs(amount)):
            _require_ok(
                _run(["ydotool", "key", f"{key_code}:1", f"{key_code}:0"]),
                "ydotool horizontal-scroll fallback",
            )
        return
    if _HAS_WLRCTL:
        dy = -amount * 15
        _require_ok(_run(["wlrctl", "pointer", "scroll", str(dy), "0"]), "wlrctl pointer scroll")
        return
    if _virtual_pointer_axis(vertical=-amount * 15):
        return
    key_code = _keycode("prior") if amount > 0 else _keycode("next")
    for _ in range(abs(amount)):
        _require_ok(
            _run(["ydotool", "key", f"{key_code}:1", f"{key_code}:0"]),
            "ydotool page-scroll fallback",
        )


def _virtual_pointer_axis(vertical: float = 0, horizontal: float = 0) -> bool:
    """Send a scroll-axis event over the root-free virtual-pointer
    protocol. Returns False (caller falls back to ydotool keypresses) if
    the compositor doesn't support the protocol, or the connection broke."""
    try:
        _wayland_input.get_virtual_pointer().axis(vertical, horizontal)
        return True
    except _wayland_input.ProtocolUnavailable:
        return False
    except OSError:
        _wayland_input.reset()
        return False


# find_elements() shells out to the *system* python3 (not nimblehands's own
# uv-managed virtualenv) to run this script, because PyGObject (the `gi`
# module, needed for AT-SPI) is a C extension tied to the system's
# gobject-introspection/glib libraries -- it's installed via the distro's
# package manager (pacman's python-gobject), not pip, and nimblehands's own
# venv has no visibility into it. This mirrors how every other capability in
# this file reaches real system state: by shelling out to a real binary
# (hyprctl, ydotool, grim) rather than importing a Python binding for it.
#
# Extents come back via Atspi.CoordType.WINDOW, not .SCREEN -- live testing
# on this Wayland/Hyprland setup found .SCREEN always reports (0, 0) as the
# origin regardless of the window's real position (Wayland doesn't let a
# client query its own absolute screen position, unlike X11, and GTK's
# AT-SPI backend doesn't work around that), while .WINDOW correctly reports
# each element's position relative to its own top-level window. find_elements()
# adds the window's real on-screen position (from hyprctl, the same source
# screenshot(window=...) already uses) to turn that into an absolute
# coordinate usable by click_at()/move_mouse(). Verified live end-to-end: a
# button's computed absolute coordinate was fed straight to click_at(), and
# it actually closed the target dialog -- not just "returned a plausible
# number".
_ATSPI_PYTHON_CANDIDATES = ("/usr/bin/python3", "/usr/local/bin/python3", "/bin/python3")

_ATSPI_SCRIPT = r"""
import gi, json, sys
gi.require_version("Atspi", "2.0")
from gi.repository import Atspi

pid = int(sys.argv[1])
role_filter = sys.argv[2] or None
name_filter = sys.argv[3] or None
results = []


def walk(acc):
    try:
        role = acc.get_role_name()
        name = acc.get_name() or ""
    except Exception:
        return
    include = True
    if role_filter and role_filter.lower() not in role.lower():
        include = False
    if name_filter and name_filter.lower() not in name.lower():
        include = False
    if include:
        try:
            e = acc.get_extents(Atspi.CoordType.WINDOW)
            if e.width > 0 and e.height > 0:
                results.append({"role": role, "name": name, "at": [e.x, e.y], "size": [e.width, e.height]})
        except Exception:
            pass
    try:
        n = acc.get_child_count()
    except Exception:
        n = 0
    for i in range(n):
        child = acc.get_child_at_index(i)
        if child is not None:
            walk(child)


desktop = Atspi.get_desktop(0)
found_app = False
for i in range(desktop.get_child_count()):
    app = desktop.get_child_at_index(i)
    if app is None:
        continue
    try:
        app_pid = app.get_process_id()
    except Exception:
        continue
    if app_pid == pid:
        found_app = True
        walk(app)

print(json.dumps({"found_app": found_app, "elements": results}))
"""


def _find_system_python3() -> str:
    for candidate in _ATSPI_PYTHON_CANDIDATES:
        if Path(candidate).exists():
            return candidate
    raise RuntimeError(
        "couldn't find a system python3 (tried: "
        + ", ".join(_ATSPI_PYTHON_CANDIDATES)
        + ") -- find_elements() needs AT-SPI's PyGObject bindings, which live "
        "outside nimblehands's own virtualenv on purpose. See README's "
        "accessibility section."
    )


def find_elements(address: str, role: str | None = None, name_contains: str | None = None) -> str:
    """Return every AT-SPI accessible element of the window at `address`
    whose role contains `role` (case-insensitive substring, e.g. "button",
    "text", "menu item") and/or whose name contains `name_contains`
    (case-insensitive substring), as a JSON list of
    {role, name, at: [x, y], size: [w, h]} -- `at`/`size` are already in
    absolute screen coordinates, ready to pass to click_at()/move_mouse().
    Pass neither filter to list everything in the window (can be large).

    Many apps -- especially Electron/Chromium-based ones like VS Code or
    Chrome -- don't expose an AT-SPI tree at all unless launched with it
    force-enabled, so this raises a clear error naming the window rather
    than silently returning nothing in that case; that's the target app's
    limitation, not a bug here.
    """
    client = _client_info(address)
    pid = client.get("pid")
    if not pid:
        raise RuntimeError(f"no pid reported by hyprctl for window {address!r}")
    python3 = _find_system_python3()
    result = _run(
        [python3, "-c", _ATSPI_SCRIPT, str(pid), role or "", name_contains or ""],
        timeout=15,
    )
    if result.returncode != 0:
        if "No module named 'gi'" in result.stderr:
            raise RuntimeError(
                "AT-SPI accessibility bindings aren't installed on this system's "
                "Python (checked "
                + python3
                + ", not nimblehands's own virtualenv -- see the comment above "
                "find_elements() in linux.py). Install at-spi2-core and "
                "python-gobject (pacman), or your distro's equivalent."
            )
        raise RuntimeError(f"AT-SPI query failed: {result.stderr.strip()}")
    data = json.loads(result.stdout)
    if not data["found_app"]:
        raise RuntimeError(
            f"no AT-SPI accessible application found for window {address!r} "
            f"(pid {pid}). Many apps -- especially Electron/Chromium-based ones "
            "like VS Code or Chrome -- don't expose an accessibility tree unless "
            "launched with it force-enabled (GTK apps: "
            "GTK_MODULES=gail:atk-bridge; Chromium-based apps: "
            "--force-renderer-accessibility). This is a limitation of the "
            "target app, not of nimblehands."
        )
    left, top = client.get("at", [0, 0])
    elements = data["elements"]
    for el in elements:
        el["at"] = [el["at"][0] + left, el["at"][1] + top]
    return json.dumps(elements)
