"""MCP server exposing Wayland/Hyprland desktop control tools.

Screen capture via grim/slurp, input injection via ydotool, window
introspection via hyprctl. Requires the ydotoold daemon running and
the current user in the `input` group (see README.md for setup).
"""

import base64
import subprocess
import tempfile
from pathlib import Path

from mcp.server.mcpserver import MCPServer
from mcp.types import ImageContent

mcp = MCPServer("claudehands")


def _run(cmd: list[str], timeout: int = 10) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)


def _require_ok(result: subprocess.CompletedProcess, action: str) -> None:
    if result.returncode != 0:
        raise RuntimeError(f"{action} failed: {result.stderr.strip() or result.stdout.strip()}")


@mcp.tool()
def screenshot(region: bool = False) -> ImageContent:
    """Capture the screen with grim. If region=True, interactively select
    a region with slurp first (opens a crosshair on the live display, not
    useful for a fully unattended agent loop)."""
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
        data = base64.b64encode(path.read_bytes()).decode("ascii")
        return ImageContent(type="image", data=data, mimeType="image/png")
    finally:
        path.unlink(missing_ok=True)


@mcp.tool()
def list_windows() -> str:
    """List open windows (title, class, address, geometry, workspace) via hyprctl."""
    result = _run(["hyprctl", "clients", "-j"])
    _require_ok(result, "hyprctl clients")
    return result.stdout


@mcp.tool()
def active_window() -> str:
    """Return info about the currently focused window via hyprctl."""
    result = _run(["hyprctl", "activewindow", "-j"])
    _require_ok(result, "hyprctl activewindow")
    return result.stdout


@mcp.tool()
def focus_window(address: str) -> str:
    """Focus a window by its hyprctl address (e.g. '0x55...'), as returned by list_windows."""
    result = _run(["hyprctl", "dispatch", "focuswindow", f"address:{address}"])
    _require_ok(result, "hyprctl focuswindow")
    return result.stdout.strip() or "ok"


@mcp.tool()
def move_mouse(x: int, y: int) -> str:
    """Move the mouse cursor to absolute screen coordinates (x, y)."""
    _require_ok(_run(["ydotool", "mousemove", "-a", str(x), str(y)]), "ydotool mousemove")
    return f"moved to {x},{y}"


@mcp.tool()
def click(button: str = "left", double: bool = False) -> str:
    """Click the mouse at its current position. button: 'left', 'right', or 'middle'."""
    codes = {"left": "0xC0", "right": "0xC1", "middle": "0xC2"}
    if button not in codes:
        raise ValueError(f"button must be one of {list(codes)}")
    clicks = 2 if double else 1
    for _ in range(clicks):
        _require_ok(_run(["ydotool", "click", codes[button]]), "ydotool click")
    return f"{'double-' if double else ''}clicked {button}"


@mcp.tool()
def click_at(x: int, y: int, button: str = "left", double: bool = False) -> str:
    """Move the mouse to (x, y) and click there. Convenience wrapper over move_mouse + click."""
    move_mouse(x, y)
    return click(button, double)


@mcp.tool()
def type_text(text: str) -> str:
    """Type a string of text via simulated keystrokes (wtype)."""
    _require_ok(_run(["wtype", text]), "wtype")
    return f"typed {len(text)} chars"


@mcp.tool()
def key(combo: str) -> str:
    """Press a key or key combo, e.g. 'ctrl+s', 'alt+Tab', 'Return', 'Escape'.
    Modifier names (wtype/xkbcommon): shift, ctrl, alt, logo (super), capslock, altgr.
    The last '+'-separated part is the key; everything before it is held as a modifier."""
    parts = [p.strip() for p in combo.split("+") if p.strip()]
    if not parts:
        raise ValueError("empty key combo")
    *mods, target = parts
    args = ["wtype"]
    for m in mods:
        args += ["-M", m]
    args += ["-k", target]
    for m in reversed(mods):
        args += ["-m", m]
    _require_ok(_run(args), "wtype key combo")
    return f"pressed {combo}"


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
