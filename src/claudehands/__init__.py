"""claudehands: a Wayland-native MCP server for desktop control under Hyprland.

Uses grim/slurp for screen capture, ydotool for mouse/keyboard input,
and hyprctl for window/workspace introspection.
"""

from .server import main

__all__ = ["main"]
