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

for _name in ("pyautogui", "uiautomation", "win32api", "win32clipboard", "win32con", "win32gui"):
    if _name not in sys.modules:
        sys.modules[_name] = MagicMock(name=_name)
