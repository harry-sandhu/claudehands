"""The one test that uses the real Windows libraries.

conftest.py swaps pyautogui/pywin32 for stubs on every platform, including
Windows, so nothing else here ever runs them. That is how screenshot() shipped
unable to work at all (pyautogui needs Pillow, which wasn't a dependency).
A fresh Python process has no stubs in it.
"""

import subprocess
import sys

import pytest


@pytest.mark.skipif(sys.platform != "win32", reason="needs real Windows")
def test_screenshot_returns_a_real_picture():
    code = (
        "from claudehands.backends import windows\n"
        "data = windows.screenshot()\n"
        "assert data[:8] == b'\\x89PNG\\r\\n\\x1a\\n', data[:8]\n"
        "print(len(data))\n"
    )
    result = subprocess.run([sys.executable, "-c", code], check=False, capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stderr
