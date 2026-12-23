"""Linux/Wayland (Hyprland) backend: grim/slurp, ydotool, wtype, hyprctl,
wl-clipboard.

Scroll prefers wlrctl (real wlr-virtual-pointer axis events) when it's
installed, and falls back to Page-Up/Page-Down keypresses via wtype when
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

import shutil
import subprocess
import tempfile
from pathlib import Path

SUPPORTS_SCROLL = True
SUPPORTS_REGION_SCREENSHOT = True
SUPPORTS_WORKSPACES = True
SUPPORTS_FLOATING = True

_CLICK_CODES = {"left": "0xC0", "right": "0xC1", "middle": "0xC2"}
_HAS_WLRCTL = shutil.which("wlrctl") is not None
_LUA_DISPATCH_HINT = "hl.dispatch"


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


def move_mouse(x: int, y: int) -> None:
    _require_ok(_run(["ydotool", "mousemove", "-a", str(x), str(y)]), "ydotool mousemove")


def click(button: str = "left", double: bool = False) -> None:
    if button not in _CLICK_CODES:
        raise ValueError(f"button must be one of {list(_CLICK_CODES)}")
    clicks = 2 if double else 1
    for _ in range(clicks):
        _require_ok(_run(["ydotool", "click", _CLICK_CODES[button]]), "ydotool click")


def type_text(text: str) -> None:
    _require_ok(_run(["wtype", text]), "wtype")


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
    """mods/target use wtype/xkbcommon names: shift, ctrl, alt, logo, capslock, altgr."""
    args = ["wtype"]
    for m in mods:
        args += ["-M", m]
    args += ["-k", target]
    for m in reversed(mods):
        args += ["-m", m]
    _require_ok(_run(args), "wtype key combo")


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
    key_name = "Prior" if amount > 0 else "Next"  # xkb names for Page_Up/Page_Down
    for _ in range(abs(amount)):
        _require_ok(_run(["wtype", "-k", key_name]), "wtype page-scroll fallback")
