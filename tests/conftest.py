"""Shared test setup.

windows.py imports pyautogui/pywin32/uiautomation, which aren't installed
on non-Windows machines (they're marked `sys_platform == 'win32'` in
pyproject.toml, so `uv sync` skips them here) -- this stubs those modules
in sys.modules with MagicMocks *before* anything imports windows.py, so
its (pure Python control-flow) logic can still be exercised and asserted
against on Linux/macOS CI, without needing real Windows APIs.
"""

import sys
from unittest.mock import MagicMock

import pytest

for _name in ("pyautogui", "uiautomation", "win32api", "win32clipboard", "win32con", "win32gui"):
    if _name not in sys.modules:
        sys.modules[_name] = MagicMock(name=_name)


@pytest.fixture(autouse=True)
def _never_touch_the_real_desktop(monkeypatch):
    """Some code paths talk to the compositor without going through
    linux._run, so without this a test run on a real session could type into
    it or move the pointer."""
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    monkeypatch.delenv("XDG_RUNTIME_DIR", raising=False)
    if sys.platform == "win32":
        return
    from nimblehands.backends import _hypr_keys, linux

    def _forbidden(cmd):
        raise AssertionError(f"a test reached the real desktop: {cmd}")

    monkeypatch.setattr(_hypr_keys, "_run", _forbidden)
    monkeypatch.setattr(linux, "_HYPRLAND_ACTIVE", False)
