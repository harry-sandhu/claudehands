"""MCP server exposing desktop-control tools, backed by whichever OS
backend `claudehands.backends.get_backend()` selects (Linux/Wayland or
Windows). See backends/linux.py and backends/windows.py for the actual
OS calls."""

import base64

from mcp.server.mcpserver import MCPServer
from mcp.types import ImageContent

from .backends import get_backend

mcp = MCPServer("claudehands")
_backend = get_backend()


@mcp.tool()
def screenshot(region: bool = False) -> ImageContent:
    """Capture the screen. If region=True, interactively select a region
    first (only supported on the Linux/Wayland backend; raises on Windows)."""
    data = base64.b64encode(_backend.screenshot(region=region)).decode("ascii")
    return ImageContent(type="image", data=data, mimeType="image/png")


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


@mcp.tool()
def move_mouse(x: int, y: int) -> str:
    """Move the mouse cursor to absolute screen coordinates (x, y)."""
    _backend.move_mouse(x, y)
    return f"moved to {x},{y}"


@mcp.tool()
def click(button: str = "left", double: bool = False) -> str:
    """Click the mouse at its current position. button: 'left', 'right', or 'middle'."""
    _backend.click(button, double)
    return f"{'double-' if double else ''}clicked {button}"


@mcp.tool()
def click_at(x: int, y: int, button: str = "left", double: bool = False) -> str:
    """Move the mouse to (x, y) and click there. Convenience wrapper over move_mouse + click."""
    move_mouse(x, y)
    return click(button, double)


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
def paste_text(text: str) -> str:
    """Set the clipboard to `text` and paste it (ctrl+v). Faster and more
    reliable than type_text for long text or special characters, but
    overwrites the current clipboard and won't work in fields that block
    paste (e.g. some password fields)."""
    _backend.paste_text(text)
    return f"pasted {len(text)} chars"


@mcp.tool()
def key(combo: str) -> str:
    """Press a key or key combo, e.g. 'ctrl+s', 'alt+Tab', 'Return', 'Escape'.
    Modifier names: shift, ctrl, alt, logo (super/win), capslock, altgr.
    The last '+'-separated part is the key; everything before it is held as
    a modifier. Names are translated per-backend; common ones (Return,
    Escape, Tab, arrow keys, f1-f12, single characters) work on both."""
    parts = [p.strip() for p in combo.split("+") if p.strip()]
    if not parts:
        raise ValueError("empty key combo")
    *mods, target = parts
    _backend.press_combo(mods, target)
    return f"pressed {combo}"


if getattr(_backend, "SUPPORTS_SCROLL", False):
    @mcp.tool()
    def scroll(amount: int) -> str:
        """Scroll the mouse wheel. Positive scrolls up, negative scrolls down."""
        _backend.scroll(amount)
        return f"scrolled {amount}"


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


if getattr(_backend, "SUPPORTS_FLOATING", False):
    @mcp.tool()
    def toggle_floating(address: str) -> str:
        """Toggle a window between tiled and floating. move_window and
        resize_window only have a visible effect on a floating window.
        Linux/Hyprland only (Windows windows are always effectively
        floating, so this isn't needed there)."""
        return _backend.toggle_floating(address)


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
