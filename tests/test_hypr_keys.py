import json
import subprocess
import sys

import pytest

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="Linux only")

from nimblehands.backends import _hypr_keys as hk
from nimblehands.backends import linux


def _have_xkbcommon() -> bool:
    try:
        return bool(hk._tables(("", "", "us", "", "")))
    except OSError:
        return False


needs_xkb = pytest.mark.skipif(not _have_xkbcommon(), reason="needs libxkbcommon and keymap data")


def _fake_hyprctl(monkeypatch, *, lua=True, layout_index=0, answers="ok", name="real-keyboard"):
    sent: list[str] = []

    def run(cmd):
        if cmd[1] == "devices":
            keyboard = {"name": name, "main": True, "layout": "us", "active_layout_index": layout_index}
            out = json.dumps({"keyboards": [keyboard]})
        elif cmd[1] == "activewindow":
            out = json.dumps({"address": "0xabc"})
        elif cmd[1] == "dispatch":
            out = "ok" if lua else "Invalid dispatcher"
        else:
            batch = cmd[2].split(" ; ")
            sent.extend(batch)
            out = "\n\n\n".join([answers] * len(batch))
        return subprocess.CompletedProcess(cmd, 0, out, "")

    monkeypatch.setattr(hk, "_run", run)
    return sent


@needs_xkb
def test_every_printable_ascii_key_is_one_x11_can_receive():
    chars, _ = hk._tables(("", "", "us", "", ""))
    ascii_chars = [chr(n) for n in range(32, 127)]
    assert all(chars[c][1] <= 255 for c in ascii_chars)
    # These two also sit on keys above 255, which XWayland apps never see.
    assert chars["#"] == ("SHIFT", 12)
    assert chars["$"] == ("SHIFT", 13)


@needs_xkb
def test_type_text_sends_one_lua_call_per_character_in_batches(monkeypatch):
    sent = _fake_hyprctl(monkeypatch)
    assert hk.type_text("aA" * 40) is True
    assert len(sent) == 80
    assert sent[1] == 'dispatch hl.dsp.send_shortcut({ mods = "SHIFT", key = "code:38", window = "address:0xabc" })'


@needs_xkb
def test_old_config_syntax(monkeypatch):
    sent = _fake_hyprctl(monkeypatch, lua=False)
    assert hk.press_combo(["ctrl", "shift"], "v") is True
    assert sent == ["dispatch sendshortcut CTRL SHIFT, code:55, address:0xabc"]


@needs_xkb
@pytest.mark.parametrize("text", ["héllo", "snowman ☃"])
def test_nothing_is_sent_when_the_layout_lacks_a_character(monkeypatch, text):
    sent = _fake_hyprctl(monkeypatch)
    assert hk.type_text(text) is False
    assert sent == []


def test_nothing_is_sent_on_a_second_layout(monkeypatch):
    sent = _fake_hyprctl(monkeypatch, layout_index=1)
    assert hk.type_text("a") is False
    assert hk.press_combo([], "a") is False
    assert sent == []


def test_nothing_is_sent_while_a_virtual_keyboard_is_the_main_one(monkeypatch):
    sent = _fake_hyprctl(monkeypatch, name="hl-virtual-keyboard-python3.12")
    assert hk.type_text("a") is False
    assert sent == []


@needs_xkb
def test_refusal_of_the_first_key_allows_the_fallback(monkeypatch):
    _fake_hyprctl(monkeypatch, answers="error")
    assert hk.type_text("abc") is False


def test_xwayland_typing_uses_ydotool_only_if_hyprland_cannot(monkeypatch):
    calls = []
    monkeypatch.setattr(linux, "_HYPRLAND_ACTIVE", True)
    monkeypatch.setattr(linux, "_focused_window_is_xwayland", lambda: True)
    monkeypatch.setattr(linux, "_run", lambda cmd, timeout=10: calls.append(cmd) or subprocess.CompletedProcess(cmd, 0, "", ""))
    monkeypatch.setattr(hk, "type_text", lambda text: True)
    linux.type_text("hi")
    assert calls == []
    monkeypatch.setattr(hk, "type_text", lambda text: False)
    linux.type_text("hi")
    assert calls == [["ydotool", "type", "--", "hi"]]
