"""Sway backend for linux.py's compositor-coupled window/workspace/cursor
calls -- used instead of the hyprctl-based implementations in linux.py
whenever Sway, not Hyprland, is the active compositor (see linux.py's
_SWAY_ACTIVE). Mouse/keyboard input (_wayland_input.py, _wayland_keyboard.py)
and the grim/slurp/wl-clipboard calls in linux.py stay completely shared and
unmodified -- both compositors are wlroots-based and speak the same Wayland
protocols for those, confirmed live against a real nested Sway session (see
STATUS.md): a root-free click landed on the right pixel and closed a real
zenity dialog, and type_text()/press_combo() typed correctly into a real
zenity text entry and submitted it.

Everything below normalizes to the exact JSON key vocabulary Hyprland's own
`hyprctl clients -j`/`activewindow -j` use (address, at, size, workspace,
floating, fullscreen, pid, class, title, xwayland) so linux.py's shared
helpers and server.py's find_window()/wait_for_window() (which read "title"/
"class" directly) need no changes to work against either compositor.

Confirmed live against a nested `sway` session (not assumed from docs):
window geometry via `get_tree`'s rect/deco_rect split (see _normalize()),
floating enable/disable/toggle, move absolute position, resize set,
fullscreen enable/disable (idempotent, unlike Hyprland's toggle-only
fullscreen dispatch -- see maximize_window()/restore_window() below), the
scratchpad move/show minimize idiom (Sway's own native primitive, used
instead of copying Hyprland's special-workspace minimize hack), workspace
switching and moving a window to a workspace without following, and the
"shell" field ("xdg_shell" vs "xwayland") distinguishing XWayland windows
from native ones, the same thing _focused_window_is_xwayland() needs.

The one confirmed real gap, found by reading `man 7 sway-ipc`'s complete
message-type table (RUN_COMMAND, GET_WORKSPACES, SUBSCRIBE, GET_OUTPUTS,
GET_TREE, GET_MARKS, GET_BAR_CONFIG, GET_VERSION, GET_BINDING_MODES,
GET_CONFIG, SEND_TICK, SYNC, GET_BINDING_STATE, GET_INPUTS, GET_SEATS) and
confirming live that GET_SEATS' real reply has no pointer coordinates in it
at all: Sway's IPC has no way to read or set the pointer's absolute screen
position, unlike Hyprland's own `cursorpos`/`movecursor` hyprctl extensions.
So get_mouse_position() is unsupported on Sway -- see
SUPPORTS_CURSOR_QUERY in linux.py, which server.py uses to leave that tool
out of the list entirely. Setting the position doesn't go through IPC at all:
linux.py uses the virtual pointer, with layout_box() from here, and
move_mouse_uncalibrated() is only its fallback.
"""

import json
import subprocess
from collections.abc import Iterator


def _run(cmd: list[str], timeout: int | None = 10) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, check=False, capture_output=True, text=True, timeout=timeout)


def _require_ok(result: subprocess.CompletedProcess, action: str) -> None:
    if result.returncode != 0:
        raise RuntimeError(f"{action} failed: {result.stderr.strip() or result.stdout.strip()}")


def _command(payload: str) -> None:
    """Run a sway command via swaymsg, raising if sway reports any part of
    it failed -- swaymsg's own exit code is 0 even when its JSON reply says
    `"success": false` (confirmed live), so the reply has to be checked
    explicitly, not just the process exit code."""
    result = _run(["swaymsg", payload])
    _require_ok(result, f"swaymsg {payload!r}")
    try:
        replies = json.loads(result.stdout)
    except ValueError:
        return
    for reply in replies:
        if isinstance(reply, dict) and not reply.get("success", True):
            raise RuntimeError(f"swaymsg {payload!r} failed: {reply.get('error', 'unknown error')}")


def _tree() -> dict:
    result = _run(["swaymsg", "-t", "get_tree"])
    _require_ok(result, "swaymsg -t get_tree")
    return json.loads(result.stdout)


def layout_box() -> tuple[int, int, int, int]:
    """(left, top, width, height) of the box around all active outputs, in
    logical coordinates."""
    result = _run(["swaymsg", "-t", "get_outputs"])
    _require_ok(result, "swaymsg -t get_outputs")
    rects = [o["rect"] for o in json.loads(result.stdout) if o.get("active")]
    if not rects:
        raise RuntimeError("sway reports no active outputs")
    left, top = min(r["x"] for r in rects), min(r["y"] for r in rects)
    right = max(r["x"] + r["width"] for r in rects)
    bottom = max(r["y"] + r["height"] for r in rects)
    return left, top, right - left, bottom - top


def _walk(node: dict) -> Iterator[dict]:
    """Yield every window container in the tree, depth-first. A window is a
    "con" or "floating_con" node with a pid -- confirmed live that a tiled
    window's own `type` switches from "con" to "floating_con" the moment it
    is floated, so both have to be checked, not just "con"."""
    if node.get("type") in ("con", "floating_con") and node.get("pid"):
        yield node
    for child in node.get("nodes", []) + node.get("floating_nodes", []):
        yield from _walk(child)


def _find_node(address: str) -> dict:
    con_id = int(address)
    for node in _walk(_tree()):
        if node["id"] == con_id:
            return node
    raise ValueError(f"no window with address {address!r}")


def _normalize(node: dict) -> dict:
    """Turn a sway tree node into the same JSON shape Hyprland's own
    `hyprctl clients -j` entries use.

    Absolute window position/size needs both sway's `rect` (the content
    area, below any title bar) and `deco_rect` (the title bar strip) --
    confirmed live: moving a window to deco_rect's reported (x, y) landed it
    exactly where requested, while rect's own (x, y) is offset downward by
    the title bar's height. So a window's true on-screen top-left is
    deco_rect's (x, y) when it has one, and its true total height is
    deco_rect's height (the title bar) plus rect's height (the content
    below it) -- rect's width already covers the whole window's width in
    every case observed. A borderless window (deco_rect all zero) falls
    back to rect's own bounds directly."""
    deco = node.get("deco_rect") or {"x": 0, "y": 0, "width": 0, "height": 0}
    rect = node["rect"]
    has_deco = deco.get("width", 0) > 0
    left = deco["x"] if has_deco else rect["x"]
    top = deco["y"] if has_deco else rect["y"]
    height = (deco["height"] if has_deco else 0) + rect["height"]
    window_properties = node.get("window_properties") or {}
    return {
        "address": str(node["id"]),
        "at": [left, top],
        "size": [rect["width"], height],
        "class": node.get("app_id") or window_properties.get("class") or "",
        "title": node.get("name") or "",
        "pid": node.get("pid"),
        "workspace": {"id": None, "name": "", "type": "regular"},
        "floating": node.get("floating") in ("user_on", "auto_on"),
        "fullscreen": node.get("fullscreen_mode", 0),
        "xwayland": node.get("shell") == "xwayland",
    }


def client_info(address: str) -> dict:
    return _normalize(_find_node(address))


def list_windows() -> str:
    return json.dumps([_normalize(n) for n in _walk(_tree())])


def active_window() -> str:
    for node in _walk(_tree()):
        if node.get("focused"):
            return json.dumps(_normalize(node))
    raise RuntimeError("sway reports no focused window")


def focus_window(address: str) -> str:
    _command(f"[con_id={int(address)}] focus")
    return "ok"


def switch_workspace(workspace: str) -> str:
    """Switch the active workspace, by number or name."""
    _command(f"workspace {workspace}")
    return "ok"


def set_window_workspace(address: str, workspace: str) -> str:
    """Move a window to a workspace without following it there."""
    _command(f"[con_id={int(address)}] move container to workspace {workspace}")
    return "ok"


def toggle_floating(address: str) -> str:
    _command(f"[con_id={int(address)}] floating toggle")
    return "ok"


def move_window(address: str, x: int, y: int) -> str:
    """Move a floating window to absolute screen coordinates. Uses sway's
    `move absolute position` (not plain `move position`, which is relative
    to the window's own workspace/output, not the whole screen -- confirmed
    from `man sway`'s own distinction between the two) so this matches the
    global-coordinate convention screenshot()/click_at()/move_mouse() all
    use elsewhere in this project.

    Checks floating state *before* sending the command, not just for the
    return value: unlike Hyprland's movewindowpixel (which silently no-ops
    on a tiled window), sway's `move absolute position` actually errors on
    one -- confirmed live ("Only floating containers can be moved to an
    absolute position") -- so skipping the command entirely on a tiled
    window is what keeps this matching Hyprland's graceful no-op instead of
    raising."""
    con_id = int(address)
    node = _find_node(address)
    if node.get("floating") not in ("user_on", "auto_on"):
        return _TILED_NO_EFFECT_NOTE
    _command(f"[con_id={con_id}] move absolute position {x} {y}")
    return "ok"


def resize_window(address: str, width: int, height: int) -> str:
    """See move_window()'s docstring: sway errors outright on resizing a
    tiled window via `resize set` with absolute pixels in the way this
    project calls it, so floating state is checked first, not just used to
    pick the return value."""
    con_id = int(address)
    node = _find_node(address)
    if node.get("floating") not in ("user_on", "auto_on"):
        return _TILED_NO_EFFECT_NOTE
    _command(f"[con_id={con_id}] resize set {width} {height}")
    return "ok"


_TILED_NO_EFFECT_NOTE = (
    "dispatched, but this window is tiled so it has no visible effect on "
    "Sway -- call toggle_floating() first"
)


def close_window(address: str) -> str:
    _command(f"[con_id={int(address)}] kill")
    return "ok"


def list_workspaces() -> str:
    result = _run(["swaymsg", "-t", "get_workspaces"])
    _require_ok(result, "swaymsg -t get_workspaces")
    return result.stdout


def minimize_window(address: str) -> str:
    """Move a window to sway's scratchpad, out of sight. Sway's native
    primitive for this (confirmed live: a scratchpad window's `visible`
    flag flips to false, same as closing it, and `scratchpad show` flips it
    back and refocuses it) -- used directly instead of copying Hyprland's
    special-workspace hack, since Sway already has a purpose-built mechanism
    for this exact thing."""
    _command(f"[con_id={int(address)}] move scratchpad")
    return "ok"


def restore_window(address: str) -> str:
    """Undo minimize_window() and/or maximize_window(). Checks the window's
    actual current state rather than assuming which one applies, the same
    reasoning as linux.py's own Hyprland restore_window()."""
    node = _find_node(address)
    con_id = int(address)
    result = "ok"
    if node.get("scratchpad_state") and node.get("scratchpad_state") != "none" and not node.get("visible", True):
        _command(f"[con_id={con_id}] scratchpad show")
        result = "ok"
    if node.get("fullscreen_mode", 0) != 0:
        _command(f"[con_id={con_id}] fullscreen disable")
        result = "ok"
    return result


def maximize_window(address: str) -> str:
    """Maximize a window (sway's `fullscreen enable`). Unlike Hyprland's
    toggle-only fullscreen dispatch, sway's enable/disable are each
    idempotent -- confirmed live (`fullscreen enable` twice in a row stays
    fullscreen, it does not toggle back off) -- so this matches Windows'
    SW_MAXIMIZE semantics directly, with no toggle caveat to document."""
    _command(f"[con_id={int(address)}] fullscreen enable")
    return "ok"


def focused_window_is_xwayland() -> bool:
    """True if the currently focused window is an XWayland surface, or if
    that can't be determined -- same reasoning and same default-to-safe
    (True) behavior as linux.py's Hyprland-specific
    _focused_window_is_xwayland(). Confirmed live: a sway tree node's
    "shell" field reads "xwayland" for a real xterm and "xdg_shell" for a
    real zenity/foot window."""
    try:
        for node in _walk(_tree()):
            if node.get("focused"):
                return node.get("shell") == "xwayland"
        return True
    except (RuntimeError, ValueError, subprocess.TimeoutExpired):
        return True


def move_mouse_uncalibrated(x: int, y: int) -> None:
    """Send an uncalibrated ydotool absolute move. Sway's IPC has no way to
    read back where the pointer actually lands (see module docstring), so
    unlike linux.py's Hyprland fallback (_calibrate_ydotool_scale), this
    can't self-correct for ydotool's own observed absolute-positioning scale
    error -- it sends (x, y) as given and hopes ydotoold's virtual device
    matches the real screen resolution 1:1. If clicks land in the wrong
    place, get_mouse_position() cannot help confirm it (it's unsupported on
    Sway, see SUPPORTS_CURSOR_QUERY in linux.py); the only way to check is a
    screenshot."""
    _require_ok(
        subprocess.run(
            ["ydotool", "mousemove", "-a", str(x), str(y)],
            check=False,
            capture_output=True,
            text=True,
            timeout=10,
        ),
        "ydotool mousemove (uncalibrated, sway)",
    )
