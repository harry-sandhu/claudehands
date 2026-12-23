"""Windows backend: pyautogui for screenshots/input, pywin32 for window
introspection.

UNTESTED ON ACTUAL WINDOWS. Written against pyautogui/pywin32's documented
APIs, but this project was built and verified end-to-end on Linux only.
Treat this file as a first draft: if something misbehaves (key names not
matching, SetForegroundWindow silently failing due to Windows' foreground-
lock restrictions, screenshot DPI scaling issues on multi-monitor setups),
that's expected until someone runs it for real and reports back.
"""

import io
import json

import pyautogui
import win32clipboard
import win32con
import win32gui

SUPPORTS_SCROLL = True
SUPPORTS_REGION_SCREENSHOT = False
SUPPORTS_WORKSPACES = False  # no equivalent of Hyprland workspaces exposed here
SUPPORTS_FLOATING = False  # windows aren't tiled; move/resize always apply

_CLICK_BUTTONS = {"left", "right", "middle"}

# wtype/xkbcommon-style names (used by server.py's shared key-combo parser)
# mapped to pyautogui's names. Anything not listed is lowercased and passed
# through as-is, which covers single characters (a, 1, ,) and names that
# already match (f1, home, end, tab, space, ...).
_KEY_MAP = {
    "return": "enter",
    "escape": "esc",
    "backspace": "backspace",
    "delete": "delete",
    "logo": "win",
    "super": "win",
    "altgr": "alt",
    "capslock": "capslock",
    "prior": "pageup",
    "next": "pagedown",
}


def _resolve_key(name: str) -> str:
    return _KEY_MAP.get(name.lower(), name.lower())


def screenshot(region: bool = False) -> bytes:
    if region:
        raise NotImplementedError(
            "interactive region selection isn't implemented on Windows; "
            "call screenshot() without region and crop if needed"
        )
    img = pyautogui.screenshot()
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _window_info(hwnd: int) -> dict:
    left, top, right, bottom = win32gui.GetWindowRect(hwnd)
    return {
        "address": hex(hwnd),
        "title": win32gui.GetWindowText(hwnd),
        "class": win32gui.GetClassName(hwnd),
        "visible": bool(win32gui.IsWindowVisible(hwnd)),
        "at": [left, top],
        "size": [right - left, bottom - top],
    }


def list_windows() -> str:
    windows = []

    def _enum(hwnd, _):
        if win32gui.IsWindowVisible(hwnd) and win32gui.GetWindowText(hwnd):
            windows.append(_window_info(hwnd))
        return True  # pywin32 stops enumeration (and raises) on a falsy return

    win32gui.EnumWindows(_enum, None)
    return json.dumps(windows)


def active_window() -> str:
    hwnd = win32gui.GetForegroundWindow()
    if not hwnd:
        raise RuntimeError("no foreground window")
    return json.dumps(_window_info(hwnd))


def focus_window(address: str) -> str:
    hwnd = int(address, 16) if address.startswith("0x") else int(address)
    # Windows restricts SetForegroundWindow from background processes; this
    # may silently no-op depending on what currently holds focus.
    win32gui.ShowWindow(hwnd, 9)  # SW_RESTORE
    win32gui.SetForegroundWindow(hwnd)
    return "ok"


def close_window(address: str) -> str:
    hwnd = int(address, 16) if address.startswith("0x") else int(address)
    win32gui.PostMessage(hwnd, win32con.WM_CLOSE, 0, 0)
    return "ok"


def move_window(address: str, x: int, y: int) -> str:
    hwnd = int(address, 16) if address.startswith("0x") else int(address)
    left, top, right, bottom = win32gui.GetWindowRect(hwnd)
    win32gui.MoveWindow(hwnd, x, y, right - left, bottom - top, True)
    return "ok"


def resize_window(address: str, width: int, height: int) -> str:
    hwnd = int(address, 16) if address.startswith("0x") else int(address)
    left, top, _, _ = win32gui.GetWindowRect(hwnd)
    win32gui.MoveWindow(hwnd, left, top, width, height, True)
    return "ok"


def move_mouse(x: int, y: int) -> None:
    pyautogui.moveTo(x, y)


def click(button: str = "left", double: bool = False) -> None:
    if button not in _CLICK_BUTTONS:
        raise ValueError(f"button must be one of {sorted(_CLICK_BUTTONS)}")
    pyautogui.click(button=button, clicks=2 if double else 1)


def drag(x1: int, y1: int, x2: int, y2: int, button: str = "left", steps: int = 10) -> None:
    """Press `button` at (x1, y1), drag to (x2, y2), then release.
    pyautogui.dragTo already moves in intermediate steps internally (via its
    `duration`), which most drag targets need to see rather than a teleport."""
    if button not in _CLICK_BUTTONS:
        raise ValueError(f"button must be one of {sorted(_CLICK_BUTTONS)}")
    pyautogui.moveTo(x1, y1)
    pyautogui.dragTo(x2, y2, duration=max(0.1, steps * 0.02), button=button)


def type_text(text: str) -> None:
    pyautogui.write(text)


def paste_text(text: str) -> None:
    """Set the clipboard to `text` via win32clipboard, then press ctrl+v.
    Clobbers the user's existing clipboard contents."""
    win32clipboard.OpenClipboard()
    try:
        win32clipboard.EmptyClipboard()
        win32clipboard.SetClipboardText(text, win32con.CF_UNICODETEXT)
    finally:
        win32clipboard.CloseClipboard()
    pyautogui.hotkey("ctrl", "v")


def press_combo(mods: list[str], target: str) -> None:
    keys = [_resolve_key(m) for m in mods] + [_resolve_key(target)]
    pyautogui.hotkey(*keys)


def scroll(amount: int) -> None:
    pyautogui.scroll(amount)
