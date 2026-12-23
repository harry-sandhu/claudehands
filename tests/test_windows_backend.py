"""Unit tests for backends/windows.py.

pyautogui/pywin32 aren't installed on non-Windows machines, so conftest.py
stubs them in sys.modules with MagicMocks before this module (or windows.py
itself) is imported. Every test here replaces the specific mocked attribute
it cares about (e.g. `windows.pyautogui.click`) with a small recording
fake, then asserts on how windows.py's own (real, unmocked) control flow
called it -- this is exercising real logic (argument building, stepping,
validation, fallback order), not the stubbed OS APIs themselves.
"""

import pytest

from claudehands.backends import windows


# -- _hwnd ---------------------------------------------------------------------


def test_hwnd_parses_hex_and_decimal():
    assert windows._hwnd("0x1a") == 26
    assert windows._hwnd("42") == 42


# -- focus_window --------------------------------------------------------------


def test_focus_window_reports_ok_when_setforegroundwindow_succeeds(monkeypatch):
    monkeypatch.setattr(windows.win32gui, "ShowWindow", lambda hwnd, flag: None, raising=False)
    monkeypatch.setattr(windows.win32gui, "SetForegroundWindow", lambda hwnd: True, raising=False)
    assert windows.focus_window("0x10") == "ok"


def test_focus_window_reports_failure_instead_of_a_false_positive(monkeypatch):
    # Regression test: an independent review found this used to always
    # return "ok" even though SetForegroundWindow's own BOOL return value
    # says whether it actually worked -- Windows' foreground-lock can make
    # it silently no-op, and the old code swallowed that signal entirely.
    monkeypatch.setattr(windows.win32gui, "ShowWindow", lambda hwnd, flag: None, raising=False)
    monkeypatch.setattr(windows.win32gui, "SetForegroundWindow", lambda hwnd: False, raising=False)
    result = windows.focus_window("0x10")
    assert result != "ok"
    assert "foreground" in result.lower() or "focus" in result.lower()


# -- click -----------------------------------------------------------------------


def test_click_rejects_bad_button():
    with pytest.raises(ValueError):
        windows.click("nonsense")


def test_click_rejects_nonpositive_clicks():
    with pytest.raises(ValueError):
        windows.click("left", clicks=0)


def test_click_calls_pyautogui_click_with_clicks(monkeypatch):
    calls = []
    monkeypatch.setattr(windows.pyautogui, "click", lambda **kw: calls.append(kw), raising=False)
    windows.click("right", clicks=3)
    assert calls == [{"button": "right", "clicks": 3}]


# -- drag ------------------------------------------------------------------------


def test_drag_moves_through_steps_and_releases_button(monkeypatch):
    move_calls = []
    down_calls = []
    up_calls = []
    monkeypatch.setattr(windows.pyautogui, "moveTo", lambda x, y: move_calls.append((x, y)), raising=False)
    monkeypatch.setattr(windows.pyautogui, "mouseDown", lambda **kw: down_calls.append(kw), raising=False)
    monkeypatch.setattr(windows.pyautogui, "mouseUp", lambda **kw: up_calls.append(kw), raising=False)
    monkeypatch.setattr(windows.time, "sleep", lambda s: None)

    windows.drag(0, 0, 100, 100, button="left", steps=4)

    assert down_calls == [{"button": "left"}]
    assert up_calls == [{"button": "left"}]
    assert len(move_calls) == 5  # initial moveTo(x1,y1) + 4 waypoints
    assert move_calls[0] == (0, 0)
    assert move_calls[-1] == (100, 100)


def test_drag_releases_button_even_if_a_move_raises(monkeypatch):
    call_count = {"n": 0}

    def flaky_move(x, y):
        call_count["n"] += 1
        if call_count["n"] == 3:
            raise RuntimeError("boom")

    down_calls = []
    up_calls = []
    monkeypatch.setattr(windows.pyautogui, "moveTo", flaky_move, raising=False)
    monkeypatch.setattr(windows.pyautogui, "mouseDown", lambda **kw: down_calls.append(kw), raising=False)
    monkeypatch.setattr(windows.pyautogui, "mouseUp", lambda **kw: up_calls.append(kw), raising=False)
    monkeypatch.setattr(windows.time, "sleep", lambda s: None)

    with pytest.raises(RuntimeError):
        windows.drag(0, 0, 100, 100, steps=5)

    assert down_calls == [{"button": "left"}]
    assert up_calls == [{"button": "left"}]


def test_drag_rejects_bad_button():
    with pytest.raises(ValueError):
        windows.drag(0, 0, 1, 1, button="nonsense")


# -- keyboard ------------------------------------------------------------------


def test_resolve_key_maps_known_names():
    assert windows._resolve_key("Return") == "enter"
    assert windows._resolve_key("LOGO") == "win"
    assert windows._resolve_key("a") == "a"


def test_key_down_presses_mods_then_target(monkeypatch):
    calls = []
    monkeypatch.setattr(windows.pyautogui, "keyDown", lambda k: calls.append(k), raising=False)
    windows.key_down(["ctrl", "shift"], "s")
    assert calls == ["ctrl", "shift", "s"]


def test_key_up_releases_target_then_mods_in_reverse(monkeypatch):
    calls = []
    monkeypatch.setattr(windows.pyautogui, "keyUp", lambda k: calls.append(k), raising=False)
    windows.key_up(["ctrl", "shift"], "s")
    assert calls == ["s", "shift", "ctrl"]


def test_press_combo_calls_hotkey_with_resolved_names(monkeypatch):
    calls = []
    monkeypatch.setattr(windows.pyautogui, "hotkey", lambda *keys: calls.append(keys), raising=False)
    windows.press_combo(["ctrl"], "Return")
    assert calls == [("ctrl", "enter")]


# -- clipboard ------------------------------------------------------------------


def test_paste_text_uses_default_ctrl_v(monkeypatch):
    combo_calls = []
    monkeypatch.setattr(windows, "press_combo", lambda mods, target: combo_calls.append((mods, target)))
    windows.paste_text("hi")
    assert combo_calls == [(["ctrl"], "v")]


def test_paste_text_uses_custom_shortcut(monkeypatch):
    combo_calls = []
    monkeypatch.setattr(windows, "press_combo", lambda mods, target: combo_calls.append((mods, target)))
    windows.paste_text("hi", mods=["ctrl", "shift"], target="v")
    assert combo_calls == [(["ctrl", "shift"], "v")]


def test_get_clipboard_returns_text_when_available(monkeypatch):
    monkeypatch.setattr(windows.win32clipboard, "IsClipboardFormatAvailable", lambda fmt: True, raising=False)
    monkeypatch.setattr(windows.win32clipboard, "GetClipboardData", lambda fmt: "hello", raising=False)
    assert windows.get_clipboard() == "hello"


def test_get_clipboard_returns_empty_when_not_text(monkeypatch):
    monkeypatch.setattr(windows.win32clipboard, "IsClipboardFormatAvailable", lambda fmt: False, raising=False)
    assert windows.get_clipboard() == ""


# -- screenshot -------------------------------------------------------------------


def test_screenshot_window_crops_to_window_rect(monkeypatch):
    monkeypatch.setattr(windows.win32gui, "GetWindowRect", lambda hwnd: (10, 20, 110, 220), raising=False)
    captured = {}

    class FakeImage:
        def save(self, buf, format):
            buf.write(b"fake-png-bytes")

    def fake_screenshot(region=None):
        captured["region"] = region
        return FakeImage()

    monkeypatch.setattr(windows.pyautogui, "screenshot", fake_screenshot, raising=False)
    data = windows.screenshot(window="0x10")
    assert captured["region"] == (10, 20, 100, 200)
    assert data == b"fake-png-bytes"


def test_screenshot_region_true_raises_notimplemented():
    with pytest.raises(NotImplementedError):
        windows.screenshot(region=True)


# -- window state ------------------------------------------------------------------


def test_minimize_window_calls_show_window_minimize(monkeypatch):
    calls = []
    monkeypatch.setattr(windows.win32gui, "ShowWindow", lambda hwnd, flag: calls.append((hwnd, flag)), raising=False)
    windows.minimize_window("0x10")
    assert calls == [(16, windows.win32con.SW_MINIMIZE)]


def test_maximize_window_calls_show_window_maximize(monkeypatch):
    calls = []
    monkeypatch.setattr(windows.win32gui, "ShowWindow", lambda hwnd, flag: calls.append((hwnd, flag)), raising=False)
    windows.maximize_window("0x10")
    assert calls == [(16, windows.win32con.SW_MAXIMIZE)]


def test_restore_window_calls_show_window_restore(monkeypatch):
    calls = []
    monkeypatch.setattr(windows.win32gui, "ShowWindow", lambda hwnd, flag: calls.append((hwnd, flag)), raising=False)
    windows.restore_window("0x10")
    assert calls == [(16, windows.win32con.SW_RESTORE)]
