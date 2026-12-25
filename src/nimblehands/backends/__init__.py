"""Picks the right OS backend. Each backend exposes the same functions;
server.py calls into whichever one `get_backend()` returns."""

import platform
from types import ModuleType


def get_backend() -> ModuleType:
    system = platform.system()
    if system == "Linux":
        from . import linux
        return linux
    if system == "Windows":
        from . import windows
        return windows
    raise RuntimeError(
        f"nimblehands has no backend for {system!r}. "
        "Supported: Linux (Wayland/Hyprland), Windows."
    )
