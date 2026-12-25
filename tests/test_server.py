"""Unit tests for server.py's own logic (combo parsing, window filtering/
polling, and tool-level composition like click_at = move_mouse + click),
as distinct from the OS backends those tools delegate to.

Every test replaces server._backend with a small in-memory fake, so these
exercise server.py's real code with no real OS calls at all.
"""

import json
import time

import pytest

from nimblehands import server


class FakeBackend:
    def __init__(self):
        self.calls = []
        self.windows = []
        self._mouse_pos = (0, 0)

    def list_windows(self):
        return json.dumps(self.windows)

    def move_mouse(self, x, y):
        self.calls.append(("move_mouse", x, y))
        self._mouse_pos = (x, y)

    def get_mouse_position(self):
        return self._mouse_pos

    def click(self, button, clicks):
        self.calls.append(("click", button, clicks))

    def scroll(self, amount, horizontal):
        self.calls.append(("scroll", amount, horizontal))

    def paste_text(self, text, mods, target):
        self.calls.append(("paste_text", text, mods, target))

    def key_down(self, mods, target):
        self.calls.append(("key_down", mods, target))

    def key_up(self, mods, target):
        self.calls.append(("key_up", mods, target))

    def active_window(self):
        return json.dumps({"address": "0xactive", "title": "Active"})

    def close_window(self, address):
        self.calls.append(("close_window", address))
        return "ok"

    def focus_window(self, address):
        self.calls.append(("focus_window", address))
        return "ok"

    def minimize_window(self, address):
        self.calls.append(("minimize_window", address))
        return "ok"

    def maximize_window(self, address):
        self.calls.append(("maximize_window", address))
        return "ok"

    def restore_window(self, address):
        self.calls.append(("restore_window", address))
        return "ok"

    def move_window(self, address, x, y):
        self.calls.append(("move_window", address, x, y))
        return "ok"

    def resize_window(self, address, width, height):
        self.calls.append(("resize_window", address, width, height))
        return "ok"

    def drag(self, x1, y1, x2, y2, button, steps):
        self.calls.append(("drag", x1, y1, x2, y2, button, steps))

    def type_text(self, text):
        self.calls.append(("type_text", text))

    def get_clipboard(self):
        return "clipboard contents"

    def screenshot(self, region, window):
        self.calls.append(("screenshot", region, window))
        return b"\x89PNG\r\nfakebytes"

    def find_elements(self, address, role, name_contains):
        self.calls.append(("find_elements", address, role, name_contains))
        return json.dumps([{"role": "button", "name": "OK", "at": [10, 20], "size": [80, 30]}])


@pytest.fixture
def fake_backend(monkeypatch):
    fb = FakeBackend()
    monkeypatch.setattr(server, "_backend", fb)
    return fb


# -- _parse_combo --------------------------------------------------------------


def test_parse_combo_splits_mods_and_target():
    mods, target = server._parse_combo("ctrl+shift+s")
    assert mods == ["ctrl", "shift"]
    assert target == "s"


def test_parse_combo_single_key_has_no_mods():
    mods, target = server._parse_combo("Escape")
    assert mods == []
    assert target == "Escape"


@pytest.mark.parametrize("combo", ["", "+", "  "])
def test_parse_combo_rejects_empty(combo):
    with pytest.raises(ValueError):
        server._parse_combo(combo)


# -- find_window / wait_for_window ----------------------------------------------


def test_find_window_filters_by_title_and_class(fake_backend):
    fake_backend.windows = [
        {"title": "Firefox - Mozilla", "class": "firefox"},
        {"title": "Terminal", "class": "kitty"},
    ]
    result = json.loads(server.find_window(title_contains="firefox"))
    assert len(result) == 1
    assert result[0]["class"] == "firefox"


def test_find_window_is_case_insensitive(fake_backend):
    fake_backend.windows = [{"title": "MyApp", "class": "myapp"}]
    assert len(json.loads(server.find_window(title_contains="myapp"))) == 1
    assert len(json.loads(server.find_window(class_contains="MYAPP"))) == 1


def test_find_window_requires_at_least_one_filter(fake_backend):
    with pytest.raises(ValueError):
        server.find_window()


def test_wait_for_window_times_out(fake_backend, monkeypatch):
    monkeypatch.setattr(time, "sleep", lambda s: None)
    fake_backend.windows = []
    with pytest.raises(TimeoutError):
        server.wait_for_window(title_contains="nonexistent", timeout=0.05, poll_interval=0.01)


def test_wait_for_window_returns_match_when_it_appears(fake_backend, monkeypatch):
    monkeypatch.setattr(time, "sleep", lambda s: None)
    fake_backend.windows = [{"title": "Notepad", "class": "notepad"}]
    result = json.loads(server.wait_for_window(title_contains="notepad"))
    assert result["class"] == "notepad"


def test_wait_for_window_closed_returns_when_window_disappears(fake_backend, monkeypatch):
    monkeypatch.setattr(time, "sleep", lambda s: None)
    fake_backend.windows = []
    assert server.wait_for_window(title_contains="notepad", closed=True) == "closed"


# -- click / click_at / scroll_at (tool-level composition) ----------------------


def test_click_double_is_shorthand_for_two_clicks(fake_backend):
    server.click(double=True)
    assert fake_backend.calls == [("click", "left", 2)]


def test_click_double_does_not_override_a_higher_explicit_clicks(fake_backend):
    server.click(double=True, clicks=3)
    assert fake_backend.calls == [("click", "left", 3)]


def test_click_at_moves_then_clicks(fake_backend):
    server.click_at(50, 60, button="right")
    assert fake_backend.calls == [("move_mouse", 50, 60), ("click", "right", 1)]


def test_scroll_at_moves_then_scrolls(fake_backend):
    server.scroll_at(10, 20, amount=3, horizontal=True)
    assert fake_backend.calls == [("move_mouse", 10, 20), ("scroll", 3, True)]


# -- paste_text shortcut parsing -------------------------------------------------


def test_paste_text_default_shortcut(fake_backend):
    server.paste_text("hello")
    assert fake_backend.calls == [("paste_text", "hello", ["ctrl"], "v")]


def test_paste_text_custom_shortcut(fake_backend):
    server.paste_text("hello", shortcut="ctrl+shift+v")
    assert fake_backend.calls == [("paste_text", "hello", ["ctrl", "shift"], "v")]


# -- wait -------------------------------------------------------------------------


def test_wait_sleeps_for_the_requested_duration(monkeypatch):
    slept = []
    monkeypatch.setattr(time, "sleep", lambda s: slept.append(s))
    result = server.wait(0.25)
    assert slept == [0.25]
    assert "0.25" in result


# -- simple window-management passthroughs -------------------------------------


def test_active_window_returns_backend_result(fake_backend):
    result = json.loads(server.active_window())
    assert result["address"] == "0xactive"


def test_close_window_passes_through(fake_backend):
    server.close_window("0xabc")
    assert fake_backend.calls == [("close_window", "0xabc")]


def test_focus_window_passes_through(fake_backend):
    server.focus_window("0xabc")
    assert fake_backend.calls == [("focus_window", "0xabc")]


def test_minimize_maximize_restore_window_pass_through(fake_backend):
    server.minimize_window("0xabc")
    server.maximize_window("0xabc")
    server.restore_window("0xabc")
    assert fake_backend.calls == [
        ("minimize_window", "0xabc"),
        ("maximize_window", "0xabc"),
        ("restore_window", "0xabc"),
    ]


def test_move_window_and_resize_window_pass_through(fake_backend):
    server.move_window("0xabc", 10, 20)
    server.resize_window("0xabc", 800, 600)
    assert fake_backend.calls == [
        ("move_window", "0xabc", 10, 20),
        ("resize_window", "0xabc", 800, 600),
    ]


def test_drag_passes_through(fake_backend):
    server.drag(0, 0, 100, 100, button="right", steps=5)
    assert fake_backend.calls == [("drag", 0, 0, 100, 100, "right", 5)]


def test_type_text_passes_through(fake_backend):
    result = server.type_text("hello")
    assert fake_backend.calls == [("type_text", "hello")]
    assert "5" in result  # len("hello")


def test_get_clipboard_returns_backend_result(fake_backend):
    assert server.get_clipboard() == "clipboard contents"


def test_screenshot_returns_base64_image_content(fake_backend):
    import base64

    result = server.screenshot(window="0xabc")
    assert fake_backend.calls == [("screenshot", False, "0xabc")]
    assert result.mime_type == "image/png"
    assert base64.b64decode(result.data) == b"\x89PNG\r\nfakebytes"


# -- key_down / key_up / release_all_keys ----------------------------------------


def test_key_down_tracks_the_held_combo(fake_backend):
    server._held_keys.clear()
    server.key_down("ctrl+shift+s")
    assert fake_backend.calls == [("key_down", ["ctrl", "shift"], "s")]
    assert (["ctrl", "shift"], "s") in server._held_keys


def test_key_up_untracks_the_combo(fake_backend):
    server._held_keys.clear()
    server.key_down("ctrl+s")
    server.key_up("ctrl+s")
    assert (["ctrl"], "s") not in server._held_keys


def test_release_all_keys_is_a_noop_when_nothing_held(fake_backend):
    server._held_keys.clear()
    assert server.release_all_keys() == "nothing was held"
    assert fake_backend.calls == []


def test_release_all_keys_releases_every_tracked_combo(fake_backend):
    server._held_keys.clear()
    server.key_down("ctrl+shift+s")
    server.key_down("alt")
    fake_backend.calls.clear()

    result = server.release_all_keys()

    assert ("key_up", ["ctrl", "shift"], "s") in fake_backend.calls
    assert ("key_up", [], "alt") in fake_backend.calls
    assert server._held_keys == []
    assert "ctrl+shift+s" in result
    assert "alt" in result


# -- find_elements ---------------------------------------------------------------
# Only registered when the real (unpatched) backend declares
# SUPPORTS_ACCESSIBILITY -- currently Linux only, so this is skipped on the
# Windows CI job, matching how the tool itself is only ever registered there.
@pytest.mark.skipif(not hasattr(server, "find_elements"), reason="backend doesn't support find_elements")
def test_find_elements_passes_through(fake_backend):
    result = server.find_elements("0xabc", role="button", name_contains="OK")
    assert fake_backend.calls == [("find_elements", "0xabc", "button", "OK")]
    assert json.loads(result) == [{"role": "button", "name": "OK", "at": [10, 20], "size": [80, 30]}]


def test_read_only_keeps_only_tools_that_change_nothing(monkeypatch):
    server_tools = server.mcp._tool_manager._tools
    monkeypatch.setattr(server.mcp._tool_manager, "_tools", dict(server_tools))
    monkeypatch.setattr(server.mcp, "run", lambda: None)
    server.main(["--read-only"])
    left = {tool.name for tool in server.mcp._tool_manager.list_tools()}
    assert "screenshot" in left
    assert left <= server._READ_ONLY_TOOLS


def test_a_misspelled_flag_stops_the_server_instead_of_allowing_everything(monkeypatch):
    monkeypatch.setattr(server.mcp, "run", lambda: pytest.fail("server started"))
    with pytest.raises(SystemExit):
        server.main(["--readonly"])
