"""MCP server exposing desktop-control tools, backed by whichever OS
backend `nimblehands.backends.get_backend()` selects (Linux/Wayland or
Windows). See backends/linux.py and backends/windows.py for the actual
OS calls."""

import argparse
import base64
import json
import time

from mcp.server.mcpserver import MCPServer
from mcp.types import ImageContent

from .backends import get_backend

mcp = MCPServer("nimblehands")
_backend = get_backend()


def _parse_combo(combo: str) -> tuple[list[str], str]:
    parts = [p.strip() for p in combo.split("+") if p.strip()]
    if not parts:
        raise ValueError("empty key combo")
    *mods, target = parts
    return mods, target


@mcp.tool()
def screenshot(region: bool = False, window: str | None = None) -> ImageContent:
    """Capture the screen. If window is given (an address from
    list_windows/active_window), captures just that window instead of the
    whole screen -- takes precedence over region if both are passed. If
    region=True (and window isn't given), interactively select a region
    first (only supported on the Linux/Wayland backend; raises on Windows).
    On Linux, a pixel in the picture is the same unit move_mouse/click_at use,
    even on a scaled display; for a window or region picture, add its top left
    position to get screen coordinates.
    On Windows with multiple monitors at different DPI/scaling settings, the
    image's pixel coordinates may not line up 1:1 with the coordinates
    move_mouse/click_at expect -- this hasn't been verified on a real
    multi-monitor Windows setup, so treat coordinates read off a screenshot
    there with extra caution and confirm with get_mouse_position."""
    data = base64.b64encode(_backend.screenshot(region=region, window=window)).decode("ascii")
    return ImageContent(type="image", data=data, mime_type="image/png")


@mcp.tool()
def wait(seconds: float) -> str:
    """Pause for `seconds` before the next tool call. For pacing chained UI
    actions (e.g. open a menu, wait for its animation, then click) without
    guessing at timing via unrelated calls."""
    time.sleep(seconds)
    return f"waited {seconds}s"


@mcp.tool()
def find_window(title_contains: str | None = None, class_contains: str | None = None) -> str:
    """Find windows by a case-insensitive substring of their title and/or
    class, without having to parse list_windows()'s full JSON yourself.
    Returns a JSON list of matches (same shape as list_windows())."""
    if title_contains is None and class_contains is None:
        raise ValueError("pass at least one of title_contains, class_contains")
    windows = json.loads(_backend.list_windows())
    matches = []
    for w in windows:
        if title_contains is not None and title_contains.lower() not in w.get("title", "").lower():
            continue
        if class_contains is not None and class_contains.lower() not in w.get("class", "").lower():
            continue
        matches.append(w)
    return json.dumps(matches)


@mcp.tool()
def wait_for_window(
    title_contains: str | None = None,
    class_contains: str | None = None,
    closed: bool = False,
    timeout: float = 10.0,
    poll_interval: float = 0.5,
) -> str:
    """Poll list_windows() until a window matching title_contains/
    class_contains appears (closed=False, the default) or disappears
    (closed=True), or `timeout` seconds pass. Returns the matching window's
    JSON (appear case) or "closed" (closed case); raises TimeoutError if
    the condition is never met. Avoids writing an ad-hoc polling loop
    around find_window() yourself."""
    if title_contains is None and class_contains is None:
        raise ValueError("pass at least one of title_contains, class_contains")
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        matches = json.loads(find_window(title_contains, class_contains))
        if closed:
            if not matches:
                return "closed"
        elif matches:
            return json.dumps(matches[0])
        time.sleep(poll_interval)
    raise TimeoutError(
        f"timed out after {timeout}s waiting for window to "
        f"{'close' if closed else 'appear'} (title_contains={title_contains!r}, "
        f"class_contains={class_contains!r})"
    )


@mcp.tool()
def list_windows() -> str:
    """List open windows (title, class, address, geometry) as a JSON string."""
    return _backend.list_windows()


@mcp.tool()
def active_window() -> str:
    """Return info about the currently focused window as a JSON string."""
    return _backend.active_window()


@mcp.tool()
def focus_window(address: str) -> str:
    """Focus a window by the address string returned by list_windows/active_window."""
    return _backend.focus_window(address)


@mcp.tool()
def close_window(address: str) -> str:
    """Close a window by its address."""
    return _backend.close_window(address)


@mcp.tool()
def minimize_window(address: str) -> str:
    """Minimize a window out of sight. Use restore_window() to bring it
    back. On Linux/Hyprland (no native minimize concept) this moves the
    window to a special workspace; on Windows it's a real SW_MINIMIZE."""
    return _backend.minimize_window(address)


@mcp.tool()
def maximize_window(address: str) -> str:
    """Maximize a window. On Windows this is idempotent (maximizing an
    already-maximized window is a no-op). On Linux/Hyprland this TOGGLES
    (Hyprland's fullscreen dispatch has no separate "maximize" vs "un-
    maximize" -- calling this twice un-maximizes); use restore_window() or
    call this again to undo."""
    return _backend.maximize_window(address)


@mcp.tool()
def restore_window(address: str) -> str:
    """Undo minimize_window() or maximize_window(). On Linux/Hyprland,
    moves the window back to the currently active workspace. On Windows,
    a real SW_RESTORE."""
    return _backend.restore_window(address)


@mcp.tool()
def move_window(address: str, x: int, y: int) -> str:
    """Move a window to absolute screen coordinates (x, y). On Linux/Hyprland
    this only has a visible effect on a floating window -- use toggle_floating
    first if the window is tiled."""
    return _backend.move_window(address, x, y)


@mcp.tool()
def resize_window(address: str, width: int, height: int) -> str:
    """Resize a window to (width, height) pixels. On Linux/Hyprland this
    only has a visible effect on a floating window -- use toggle_floating
    first if the window is tiled."""
    return _backend.resize_window(address, width, height)


if getattr(_backend, "SUPPORTS_CURSOR_QUERY", True):
    @mcp.tool()
    def get_mouse_position() -> str:
        """Return the cursor's current absolute screen coordinates as
        "x,y" -- e.g. to verify a move_mouse/drag actually landed where
        requested. Not available on Sway: its IPC has no way to read the
        pointer's current position at all (unlike Hyprland's own hyprctl
        extension for this), so this tool isn't registered there."""
        x, y = _backend.get_mouse_position()
        return f"{x},{y}"


@mcp.tool()
def move_mouse(x: int, y: int) -> str:
    """Move the mouse cursor to absolute screen coordinates (x, y). On
    Windows with multiple monitors at different DPI/scaling settings,
    coordinates read from a screenshot may not line up 1:1 with what this
    expects (unverified on a real multi-monitor Windows setup) -- use
    get_mouse_position() to confirm where the cursor actually landed if a
    click seems off."""
    _backend.move_mouse(x, y)
    return f"moved to {x},{y}"


@mcp.tool()
def click(button: str = "left", double: bool = False, clicks: int = 1) -> str:
    """Click the mouse at its current position. button: 'left', 'right', or
    'middle'. double=True is shorthand for clicks=2 (kept for backward
    compatibility); pass clicks=3 for a triple-click (e.g. select a whole
    line/paragraph in most editors). If both are given, whichever asks for
    more clicks wins."""
    n = max(clicks, 2) if double else clicks
    _backend.click(button, n)
    return f"clicked {button} x{n}"


@mcp.tool()
def click_at(x: int, y: int, button: str = "left", double: bool = False, clicks: int = 1) -> str:
    """Move the mouse to (x, y) and click there. Convenience wrapper over move_mouse + click."""
    move_mouse(x, y)
    return click(button, double, clicks)


@mcp.tool()
def drag(x1: int, y1: int, x2: int, y2: int, button: str = "left", steps: int = 10) -> str:
    """Press `button` at (x1, y1), drag to (x2, y2) through intermediate
    mouse movements, then release. Use for drag-and-drop, sliders, canvas
    drawing, or text selection by dragging. `steps` controls how many
    intermediate positions the pointer passes through (more = smoother,
    slower); most targets only recognize a drag if the pointer visibly
    travels rather than teleporting."""
    _backend.drag(x1, y1, x2, y2, button, steps)
    return f"dragged {button} from {x1},{y1} to {x2},{y2}"


@mcp.tool()
def type_text(text: str) -> str:
    """Type a string of text via simulated keystrokes."""
    _backend.type_text(text)
    return f"typed {len(text)} chars"


@mcp.tool()
def paste_text(text: str, shortcut: str = "ctrl+v") -> str:
    """Set the clipboard to `text` and paste it. Faster and more reliable
    than type_text for long text or special characters, but overwrites the
    current clipboard and won't work in fields that block paste (e.g. some
    password fields). `shortcut` overrides the paste keystroke itself --
    e.g. some terminal emulators use "ctrl+shift+v" instead, since plain
    ctrl+v already does something else there."""
    mods, target = _parse_combo(shortcut)
    _backend.paste_text(text, mods, target)
    return f"pasted {len(text)} chars"


@mcp.tool()
def get_clipboard() -> str:
    """Read the current clipboard contents as text. Returns an empty
    string if the clipboard is empty or doesn't hold text."""
    return _backend.get_clipboard()


@mcp.tool()
def key(combo: str) -> str:
    """Press a key or key combo, e.g. 'ctrl+s', 'alt+Tab', 'Return', 'Escape'.
    Modifier names: shift, ctrl, alt, logo (super/win), capslock, altgr.
    The last '+'-separated part is the key; everything before it is held as
    a modifier. Names are translated per-backend; common ones (Return,
    Escape, Tab, arrow keys, f1-f12, single characters) work on both."""
    mods, target = _parse_combo(combo)
    _backend.press_combo(mods, target)
    return f"pressed {combo}"


_held_keys: list[tuple[list[str], str]] = []


@mcp.tool()
def key_down(combo: str) -> str:
    """Press and hold a key or key combo without releasing it -- e.g. to
    hold an arrow key while taking a screenshot to capture continuous,
    held-key-driven behavior (a game's movement, a slider drag via
    keyboard, etc.). Pair with key_up() using the same combo string to
    release; forgetting to call key_up() leaves the key held for the rest
    of the session -- if that happens (or you've lost track of what's
    still held), call release_all_keys() to recover."""
    mods, target = _parse_combo(combo)
    _backend.key_down(mods, target)
    _held_keys.append((mods, target))
    return f"holding {combo}"


@mcp.tool()
def key_up(combo: str) -> str:
    """Release a key or key combo previously held with key_down(). Pass the
    same combo string."""
    mods, target = _parse_combo(combo)
    _backend.key_up(mods, target)
    if (mods, target) in _held_keys:
        _held_keys.remove((mods, target))
    return f"released {combo}"


@mcp.tool()
def release_all_keys() -> str:
    """Release every key/combo currently held via key_down() that hasn't
    been released yet with key_up() -- a recovery tool for when a key was
    left stuck held (a forgotten key_up(), an interrupted sequence, or
    just losing track of what's still down). Safe to call even if nothing
    is held."""
    if not _held_keys:
        return "nothing was held"
    released = []
    for mods, target in list(_held_keys):
        _backend.key_up(mods, target)
        released.append("+".join([*mods, target]))
        _held_keys.remove((mods, target))
    return f"released: {', '.join(released)}"


if getattr(_backend, "SUPPORTS_SCROLL", False):
    @mcp.tool()
    def scroll(amount: int, horizontal: bool = False) -> str:
        """Scroll the mouse wheel wherever the cursor currently is. Positive
        scrolls up (or right if horizontal=True), negative scrolls down (or
        left). `amount`'s real-world size is backend- and environment-
        dependent, not a fixed "notch" count: on Linux with `wlrctl`
        installed it's roughly wheel notches, but without `wlrctl` it falls
        back to whole Page-Up/Page-Down keypresses per unit -- amount=3
        could page down three full screens instead of nudging three
        notches. Start with a small amount and check the result (e.g. via
        screenshot) before scrolling further."""
        _backend.scroll(amount, horizontal)
        return f"scrolled {amount}{' horizontally' if horizontal else ''}"

    @mcp.tool()
    def scroll_at(x: int, y: int, amount: int, horizontal: bool = False) -> str:
        """Move the mouse to (x, y) and scroll there. Convenience wrapper
        over move_mouse + scroll, for targeting a specific scrollable area
        without a separate move_mouse call first. See scroll() for why
        `amount`'s real-world size isn't a fixed unit."""
        move_mouse(x, y)
        return scroll(amount, horizontal)


if getattr(_backend, "SUPPORTS_WORKSPACES", False):
    @mcp.tool()
    def switch_workspace(workspace: str) -> str:
        """Switch the active workspace. `workspace` can be a number ("3"),
        a relative move ("+1", "-1"), or a special-workspace name
        ("special:foo"). Linux/Hyprland only."""
        return _backend.switch_workspace(workspace)

    @mcp.tool()
    def set_window_workspace(address: str, workspace: str) -> str:
        """Move a window to a workspace without switching to it. Use this to
        "minimize" (move to a special workspace, e.g. "special:minimized")
        and to restore it (move back to a normal workspace number).
        Linux/Hyprland only."""
        return _backend.set_window_workspace(address, workspace)

    @mcp.tool()
    def list_workspaces() -> str:
        """List all workspaces (id, name, window count, monitor) as a JSON
        string. Linux/Hyprland only."""
        return _backend.list_workspaces()


if getattr(_backend, "SUPPORTS_FLOATING", False):
    @mcp.tool()
    def toggle_floating(address: str) -> str:
        """Toggle a window between tiled and floating. move_window and
        resize_window only have a visible effect on a floating window.
        Linux/Hyprland only (Windows windows are always effectively
        floating, so this isn't needed there)."""
        return _backend.toggle_floating(address)


if getattr(_backend, "SUPPORTS_ACCESSIBILITY", False):
    @mcp.tool()
    def find_elements(address: str, role: str | None = None, name_contains: str | None = None) -> str:
        """Find UI elements inside the window at `address` by accessibility
        role and/or name, instead of guessing coordinates from a screenshot.
        `role` and `name_contains` are both case-insensitive substrings
        (e.g. role="button", name_contains="Save") -- pass neither to list
        everything in the window. Returns a JSON list of
        {role, name, at: [x, y], size: [w, h]}; `at`/`size` are already
        absolute screen coordinates, ready to pass straight to
        click_at()/move_mouse() (e.g. click the center of a result's box).

        Linux/Hyprland only, and only works for apps that expose an AT-SPI
        accessibility tree -- many apps don't by default (notably
        Electron/Chromium ones like VS Code or Chrome), in which case this
        raises a clear error naming the window rather than returning
        nothing; that's a limitation of the target app, not of this tool."""
        return _backend.find_elements(address, role, name_contains)


# The only tools kept by --read-only. A list of what stays, so a tool added
# later is left out until someone decides it changes nothing.
_READ_ONLY_TOOLS = {
    "screenshot", "wait", "find_window", "wait_for_window", "list_windows", "active_window",
    "get_mouse_position", "list_workspaces", "find_elements",
}


def _make_read_only() -> None:
    for tool in list(mcp._tool_manager.list_tools()):
        if tool.name not in _READ_ONLY_TOOLS:
            mcp.remove_tool(tool.name)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="nimblehands", description="Desktop-control MCP server.")
    parser.add_argument(
        "--read-only",
        action="store_true",
        help="offer only tools that look at the screen: nothing that clicks, types or changes windows",
    )
    if parser.parse_args(argv).read_only:
        _make_read_only()
    mcp.run()


if __name__ == "__main__":
    main()
