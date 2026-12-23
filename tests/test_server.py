"""Unit tests for server.py's own logic (combo parsing, window filtering/
polling, and tool-level composition like click_at = move_mouse + click),
as distinct from the OS backends those tools delegate to.

Every test replaces server._backend with a small in-memory fake, so these
exercise server.py's real code with no real OS calls at all.
"""

import json
import time

import pytest

from claudehands import server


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
