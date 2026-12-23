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
import time

import pyautogui
import win32api
import win32clipboard
import win32con
import win32gui

from ._common import waypoints

SUPPORTS_SCROLL = True
SUPPORTS_REGION_SCREENSHOT = False
SUPPORTS_WORKSPACES = False  # no equivalent of Hyprland workspaces exposed here
SUPPORTS_FLOATING = False  # windows aren't tiled; move/resize always apply
SUPPORTS_ACCESSIBILITY = False  # UI Automation isn't implemented here yet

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


def _hwnd(address: str) -> int:
    return int(address, 16) if address.startswith("0x") else int(address)


def screenshot(region: bool = False, window: str | None = None) -> bytes:
    """Capture the screen. `window`, if given, crops to that window's
    current rect instead of the whole screen -- takes precedence over
    `region` if both are passed."""
    if window is not None:
        left, top, right, bottom = win32gui.GetWindowRect(_hwnd(window))
        img = pyautogui.screenshot(region=(left, top, right - left, bottom - top))
    elif region:
        raise NotImplementedError(
            "interactive region selection isn't implemented on Windows; "
            "call screenshot() without region and crop if needed"
        )
    else:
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

    def _enum(hwnd: int, _: int) -> bool:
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
    hwnd = _hwnd(address)
    # Windows restricts SetForegroundWindow from background processes; this
    # may silently no-op depending on what currently holds focus.
    # SetForegroundWindow returns a BOOL indicating whether it actually
    # worked (per the Win32 API docs) -- check it instead of unconditionally
    # reporting "ok", so a caller (an LLM agent, typically) that acts on
    # this result has an honest signal rather than a false positive.
    win32gui.ShowWindow(hwnd, 9)  # SW_RESTORE
    succeeded = win32gui.SetForegroundWindow(hwnd)
    if not succeeded:
        return "window shown but may not have gained focus (Windows foreground-lock restriction)"
    return "ok"


def close_window(address: str) -> str:
    win32gui.PostMessage(_hwnd(address), win32con.WM_CLOSE, 0, 0)
    return "ok"


def move_window(address: str, x: int, y: int) -> str:
    hwnd = _hwnd(address)
    left, top, right, bottom = win32gui.GetWindowRect(hwnd)
    win32gui.MoveWindow(hwnd, x, y, right - left, bottom - top, True)
    return "ok"


def resize_window(address: str, width: int, height: int) -> str:
    hwnd = _hwnd(address)
    left, top, _, _ = win32gui.GetWindowRect(hwnd)
    win32gui.MoveWindow(hwnd, left, top, width, height, True)
    return "ok"


def minimize_window(address: str) -> str:
    win32gui.ShowWindow(_hwnd(address), win32con.SW_MINIMIZE)
    return "ok"


def maximize_window(address: str) -> str:
    """Unlike Linux's maximize_window (which toggles), this is idempotent:
    maximizing an already-maximized window is a no-op, matching native
    Windows SW_MAXIMIZE semantics."""
    win32gui.ShowWindow(_hwnd(address), win32con.SW_MAXIMIZE)
    return "ok"


def restore_window(address: str) -> str:
    """Undo minimize_window() or maximize_window()."""
    win32gui.ShowWindow(_hwnd(address), win32con.SW_RESTORE)
    return "ok"


def get_mouse_position() -> tuple[int, int]:
    return win32api.GetCursorPos()


def move_mouse(x: int, y: int) -> None:
    pyautogui.moveTo(x, y)


def click(button: str = "left", clicks: int = 1) -> None:
    if button not in _CLICK_BUTTONS:
        raise ValueError(f"button must be one of {sorted(_CLICK_BUTTONS)}")
    if clicks < 1:
        raise ValueError("clicks must be >= 1")
    pyautogui.click(button=button, clicks=clicks)


def drag(x1: int, y1: int, x2: int, y2: int, button: str = "left", steps: int = 10) -> None:
    """Press `button` at (x1, y1), move through `steps` intermediate
    positions to (x2, y2), then release. Steps manually rather than via
    pyautogui.dragTo(duration=...): dragTo's duration controls *timing*,
    not the number of intermediate points actually sent, so `steps` there
    didn't mean the same thing it does on the Linux backend (more steps
    there just stretched the same motion over more time, not more visible
    waypoints) -- this matches Linux's contract instead, where `steps` is
    the number of waypoints the pointer visibly passes through."""
    if button not in _CLICK_BUTTONS:
        raise ValueError(f"button must be one of {sorted(_CLICK_BUTTONS)}")
    pyautogui.moveTo(x1, y1)
    pyautogui.mouseDown(button=button)
    try:
        for x, y in waypoints(x1, y1, x2, y2, steps):
            pyautogui.moveTo(x, y)
            time.sleep(0.02)
    finally:
        pyautogui.mouseUp(button=button)


def type_text(text: str) -> None:
    pyautogui.write(text)


def paste_text(text: str, mods: list[str] | None = None, target: str = "v") -> None:
    """Set the clipboard to `text`, then press the paste shortcut (default
    ctrl+v). Clobbers the user's existing clipboard contents. `mods`/
    `target` override the shortcut itself, for apps that don't use plain
    ctrl+v."""
    mods = ["ctrl"] if mods is None else mods
    win32clipboard.OpenClipboard()
    try:
        win32clipboard.EmptyClipboard()
        win32clipboard.SetClipboardText(text, win32con.CF_UNICODETEXT)
    finally:
        win32clipboard.CloseClipboard()
    press_combo(mods, target)


def get_clipboard() -> str:
    """Read the current clipboard contents as text. Returns an empty
    string if the clipboard doesn't hold text (e.g. empty, or an image)."""
    win32clipboard.OpenClipboard()
    try:
        if not win32clipboard.IsClipboardFormatAvailable(win32con.CF_UNICODETEXT):
            return ""
        return win32clipboard.GetClipboardData(win32con.CF_UNICODETEXT)
    finally:
        win32clipboard.CloseClipboard()


def press_combo(mods: list[str], target: str) -> None:
    keys = [_resolve_key(m) for m in mods] + [_resolve_key(target)]
    pyautogui.hotkey(*keys)


def key_down(mods: list[str], target: str) -> None:
    """Press `target` (and hold `mods`) down without releasing. Pair with
    key_up() using the same arguments to release."""
    for m in mods:
        pyautogui.keyDown(_resolve_key(m))
    pyautogui.keyDown(_resolve_key(target))


def key_up(mods: list[str], target: str) -> None:
    """Release a key/combo previously held with key_down(). Pass the same
    mods/target."""
    pyautogui.keyUp(_resolve_key(target))
    for m in reversed(mods):
        pyautogui.keyUp(_resolve_key(m))


def scroll(amount: int, horizontal: bool = False) -> None:
    if horizontal:
        pyautogui.hscroll(amount)
    else:
        pyautogui.scroll(amount)
