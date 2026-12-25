"""Unit tests for backends/_wayland_keyboard.py.

Same approach as test_wayland_input.py: wire-format/keymap-generation
helpers are tested directly, and the handshake/request-sending logic is
tested against a `_FakeSocket` that records sendall()/sendmsg() calls and
serves recv() from a pre-scripted byte stream, standing in for a
compositor's responses. None of this touches a real Wayland socket.
"""

import socket
import struct
import sys

import pytest

from nimblehands.backends import _wayland_keyboard as wk

_NEEDS_AF_UNIX = pytest.mark.skipif(
    not hasattr(socket, "AF_UNIX"), reason="this platform's socket module has no AF_UNIX"
)

# set_keymap() unlinks its temp file right after opening it (the standard
# POSIX idiom for anonymous-ish memory backing -- see its docstring), which
# Windows refuses: you can't unlink a file another handle still has open
# there. This module is never used on Windows anyway (only linux.py imports
# it), so tests that exercise set_keymap() for real are POSIX-only rather
# than worth reworking the implementation's Unix idiom to accommodate a
# platform it never runs on.
_NEEDS_POSIX_TEMPFILE_UNLINK = pytest.mark.skipif(
    sys.platform == "win32", reason="set_keymap()'s delete-while-open temp file idiom is POSIX-only"
)

# -- keymap-generation helpers ------------------------------------------------------


def test_keysym_name_uses_bare_character_for_ascii_letters_and_digits():
    assert wk._keysym_name("a") == "a"
    assert wk._keysym_name("A") == "A"
    assert wk._keysym_name("7") == "7"


def test_keysym_name_uses_table_for_ascii_punctuation():
    assert wk._keysym_name("_") == "underscore"
    assert wk._keysym_name("!") == "exclam"


def test_keysym_name_falls_back_to_unicode_keysym_for_non_ascii():
    assert wk._keysym_name("\u20ac") == "U20AC"  # Euro sign
    assert wk._keysym_name("\U0001f600") == "U1F600"  # grinning face emoji


def test_chunk_text_reproduces_original_when_concatenated():
    text = "Hello, World! 123 test_underscore"
    chunks = wk._chunk_text(text, max_distinct=5)
    assert "".join(chunks) == text


def test_chunk_text_each_chunk_has_at_most_max_distinct_chars():
    text = "aaabbbcccdddeee"
    chunks = wk._chunk_text(text, max_distinct=3)
    for chunk in chunks:
        assert len(set(chunk)) <= 3


def test_chunk_text_single_chunk_when_under_the_limit():
    assert wk._chunk_text("abc", max_distinct=180) == ["abc"]


def test_build_typing_keymap_assigns_one_keycode_per_distinct_character():
    keymap_text, keycodes = wk._build_typing_keymap("aba")
    assert len(keycodes) == 3
    assert keycodes[0] == keycodes[2]  # repeated 'a' reuses the same keycode
    assert keycodes[0] != keycodes[1]
    assert "xkb_keymap" in keymap_text
    assert 'symbols = [ a ]' in keymap_text
    assert 'symbols = [ b ]' in keymap_text


def test_build_typing_keymap_keycodes_start_at_first_dynamic_keycode():
    _, keycodes = wk._build_typing_keymap("x")
    assert keycodes == [wk._FIRST_DYNAMIC_KEYCODE]


def test_build_typing_keymap_uses_unicode_keysym_for_emoji():
    keymap_text, _ = wk._build_typing_keymap("\U0001f600")
    assert "U1F600" in keymap_text


def test_build_named_keymap_covers_every_named_keysym():
    name_to_keycode, keymap_text = wk._build_named_keymap()
    assert set(name_to_keycode) == set(wk.NAMED_KEYSYMS)
    assert "xkb_keymap" in keymap_text
    # Keys sharing a keysym (e.g. "return"/"enter" both -> Return) share a keycode.
    assert name_to_keycode["return"] == name_to_keycode["enter"]
    assert name_to_keycode["ctrl"] != name_to_keycode["shift"]


def test_mod_bitmask_sums_known_modifiers():
    assert wk._mod_bitmask(["ctrl", "shift"]) == wk.MOD_CONTROL | wk.MOD_SHIFT


def test_mod_bitmask_ignores_non_modifier_names():
    assert wk._mod_bitmask(["a"]) == 0


# -- handshake ------------------------------------------------------------------


class _FakeSocket:
    """Stands in for a real AF_UNIX socket, same role as
    test_wayland_input.py's _FakeSocket."""

    def __init__(self, recv_stream: bytes = b""):
        self.sent: list[bytes] = []
        self.sent_fds: list[int] = []
        self._buf = recv_stream
        self.closed = False

    def settimeout(self, _):
        pass

    def connect(self, _):
        pass

    def sendall(self, data: bytes) -> None:
        self.sent.append(data)

    def sendmsg(self, buffers, ancdata=()) -> None:
        self.sent.append(b"".join(buffers))
        for level, type_, payload in ancdata:
            if level == socket.SOL_SOCKET and type_ == socket.SCM_RIGHTS:
                (fd,) = struct.unpack("i", payload)
                self.sent_fds.append(fd)

    def recv(self, n: int) -> bytes:
        chunk, self._buf = self._buf[:n], self._buf[n:]
        return chunk

    def close(self):
        self.closed = True


def _global_event(name: int, interface: str, version: int) -> bytes:
    body = struct.pack("<I", name) + wk._pack_string(interface) + struct.pack("<I", version)
    return wk._message(wk._WL_REGISTRY_ID, 0, body)


def _callback_done_event() -> bytes:
    return wk._message(wk._WL_SYNC_CALLBACK_ID, 0, struct.pack("<I", 0))


def _patch_socket(monkeypatch, fake_sock):
    monkeypatch.setattr(wk.socket, "socket", lambda *a, **kw: fake_sock)
    monkeypatch.setattr(wk, "_wayland_socket_path", lambda: "/fake/wayland-socket")


@_NEEDS_AF_UNIX
def test_handshake_binds_both_seat_and_manager(monkeypatch):
    stream = (
        _global_event(42, wk._MANAGER_INTERFACE, 1) + _global_event(99, wk._SEAT_INTERFACE, 7) + _callback_done_event()
    )
    fake_sock = _FakeSocket(stream)
    _patch_socket(monkeypatch, fake_sock)

    wk._VirtualKeyboard()

    sent = b"".join(fake_sock.sent)
    assert struct.pack("<I", 42) in sent  # bound the manager's registry name
    assert struct.pack("<I", 99) in sent  # bound the seat's registry name
    assert wk._MANAGER_INTERFACE.encode() in sent
    assert wk._SEAT_INTERFACE.encode() in sent


@_NEEDS_AF_UNIX
def test_handshake_raises_protocol_unavailable_when_manager_not_advertised(monkeypatch):
    stream = _global_event(99, wk._SEAT_INTERFACE, 7) + _callback_done_event()
    fake_sock = _FakeSocket(stream)
    _patch_socket(monkeypatch, fake_sock)

    with pytest.raises(wk.ProtocolUnavailable):
        wk._VirtualKeyboard()
    assert fake_sock.closed


@_NEEDS_AF_UNIX
def test_handshake_raises_protocol_unavailable_when_seat_not_advertised(monkeypatch):
    stream = _global_event(42, wk._MANAGER_INTERFACE, 1) + _callback_done_event()
    fake_sock = _FakeSocket(stream)
    _patch_socket(monkeypatch, fake_sock)

    with pytest.raises(wk.ProtocolUnavailable):
        wk._VirtualKeyboard()
    assert fake_sock.closed


@_NEEDS_AF_UNIX
def test_handshake_raises_protocol_unavailable_on_connect_failure(monkeypatch):
    class _RefusingSocket(_FakeSocket):
        def connect(self, _):
            raise OSError("no such file or directory")

    fake_sock = _RefusingSocket()
    _patch_socket(monkeypatch, fake_sock)

    with pytest.raises(wk.ProtocolUnavailable):
        wk._VirtualKeyboard()


# -- key / modifiers requests --------------------------------------------------------


def _bare_keyboard(fake_sock: _FakeSocket) -> "wk._VirtualKeyboard":
    keyboard = wk._VirtualKeyboard.__new__(wk._VirtualKeyboard)
    keyboard._sock = fake_sock
    keyboard._uploaded_keymap_text = None
    return keyboard


def test_key_sends_evdev_keycode_not_xkb_keycode():
    # Regression test: the wire "key" argument is evdev scancode space,
    # which the compositor maps to an XKB keycode by adding 8. Sending the
    # XKB keycode unadjusted silently types nothing (see key()'s docstring
    # for the live-confirmed failure this guards against).
    fake_sock = _FakeSocket()
    keyboard = _bare_keyboard(fake_sock)
    keyboard.key(wk._FIRST_DYNAMIC_KEYCODE, True)

    _, size_and_opcode = struct.unpack("<II", fake_sock.sent[0][:8])
    assert size_and_opcode & 0xFFFF == wk._OP_KEY
    _, sent_keycode, state = struct.unpack_from("<III", fake_sock.sent[0], 8)
    assert sent_keycode == wk._FIRST_DYNAMIC_KEYCODE - 8
    assert state == wk._KEY_STATE_PRESSED


def test_key_release_sends_released_state():
    fake_sock = _FakeSocket()
    keyboard = _bare_keyboard(fake_sock)
    keyboard.key(wk._FIRST_DYNAMIC_KEYCODE, False)

    _, _, state = struct.unpack_from("<III", fake_sock.sent[0], 8)
    assert state == wk._KEY_STATE_RELEASED


def test_modifiers_sends_bitmask_in_depressed_field():
    fake_sock = _FakeSocket()
    keyboard = _bare_keyboard(fake_sock)
    keyboard.modifiers(wk.MOD_CONTROL)

    _, size_and_opcode = struct.unpack("<II", fake_sock.sent[0][:8])
    assert size_and_opcode & 0xFFFF == wk._OP_MODIFIERS
    depressed, latched, locked, group = struct.unpack_from("<IIII", fake_sock.sent[0], 8)
    assert depressed == wk.MOD_CONTROL
    assert (latched, locked, group) == (0, 0, 0)


@_NEEDS_POSIX_TEMPFILE_UNLINK
def test_set_keymap_sends_fd_and_skips_reupload_of_unchanged_keymap():
    fake_sock = _FakeSocket()
    keyboard = _bare_keyboard(fake_sock)
    keyboard.set_keymap("xkb_keymap { };")
    assert len(fake_sock.sent) == 1
    assert len(fake_sock.sent_fds) == 1

    keyboard.set_keymap("xkb_keymap { };")  # same text -- no re-upload
    assert len(fake_sock.sent) == 1

    keyboard.set_keymap("xkb_keymap { different };")  # different text -- re-uploads
    assert len(fake_sock.sent) == 2


# -- get_virtual_keyboard() caching --------------------------------------------------


def test_get_virtual_keyboard_caches_unavailable_result(monkeypatch):
    wk.reset()
    attempts = {"n": 0}

    def flaky_init(self):
        attempts["n"] += 1
        raise wk.ProtocolUnavailable("nope")

    monkeypatch.setattr(wk._VirtualKeyboard, "__init__", flaky_init)

    with pytest.raises(wk.ProtocolUnavailable):
        wk.get_virtual_keyboard()
    with pytest.raises(wk.ProtocolUnavailable):
        wk.get_virtual_keyboard()

    assert attempts["n"] == 1  # second call used the cached "unavailable" memo
    wk.reset()


def test_get_virtual_keyboard_caches_the_connection(monkeypatch):
    wk.reset()
    created = {"n": 0}

    def fake_init(self):
        created["n"] += 1
        self._sock = _FakeSocket()
        self._uploaded_keymap_text = None

    monkeypatch.setattr(wk._VirtualKeyboard, "__init__", fake_init)

    first = wk.get_virtual_keyboard()
    second = wk.get_virtual_keyboard()

    assert first is second
    assert created["n"] == 1
    wk.reset()


def test_reset_clears_cache_so_next_call_reconnects(monkeypatch):
    wk.reset()
    created = {"n": 0}

    def fake_init(self):
        created["n"] += 1
        self._sock = _FakeSocket()
        self._uploaded_keymap_text = None

    monkeypatch.setattr(wk._VirtualKeyboard, "__init__", fake_init)

    wk.get_virtual_keyboard()
    wk.reset()
    wk.get_virtual_keyboard()

    assert created["n"] == 2
    wk.reset()


# -- public type_text / press_combo / key_down / key_up ------------------------------


@_NEEDS_POSIX_TEMPFILE_UNLINK
def test_type_text_presses_and_releases_each_keycode(monkeypatch):
    wk.reset()
    fake_sock = _FakeSocket()
    monkeypatch.setattr(wk._VirtualKeyboard, "__init__", lambda self: None)
    monkeypatch.setattr(wk, "get_virtual_keyboard", lambda: _bare_keyboard(fake_sock))

    wk.type_text("ab")

    # one keymap upload + 2 chars x (press + release) = 5 sent messages
    assert len(fake_sock.sent) == 5
    wk.reset()


@_NEEDS_POSIX_TEMPFILE_UNLINK
def test_press_combo_sends_modifiers_bracketing_the_target_key(monkeypatch):
    fake_sock = _FakeSocket()
    monkeypatch.setattr(wk, "get_virtual_keyboard", lambda: _bare_keyboard(fake_sock))

    wk.press_combo(["ctrl"], "c")

    opcodes = []
    for msg in fake_sock.sent:
        _, size_and_opcode = struct.unpack("<II", msg[:8])
        opcodes.append(size_and_opcode & 0xFFFF)
    # keymap upload, ctrl down, modifiers(set), c down, c up, modifiers(clear), ctrl up
    assert opcodes == [
        wk._OP_KEYMAP,
        wk._OP_KEY,
        wk._OP_MODIFIERS,
        wk._OP_KEY,
        wk._OP_KEY,
        wk._OP_MODIFIERS,
        wk._OP_KEY,
    ]


@_NEEDS_POSIX_TEMPFILE_UNLINK
def test_key_down_then_key_up_presses_then_releases(monkeypatch):
    fake_sock = _FakeSocket()
    keyboard = _bare_keyboard(fake_sock)
    monkeypatch.setattr(wk, "get_virtual_keyboard", lambda: keyboard)

    wk.key_down(["shift"], "a")
    wk.key_up(["shift"], "a")

    # key_down: keymap, shift-down, modifiers(set), a-down (no release yet)
    # key_up: a-up, modifiers(clear), shift-up (keymap already current, no re-upload)
    assert len(fake_sock.sent) == 7


def test_named_key_rejects_unknown_name():
    fake_sock = _FakeSocket()
    keyboard = _bare_keyboard(fake_sock)
    with pytest.raises(ValueError):
        wk._named_key(keyboard, "not_a_real_key")


def test_the_keyboard_is_destroyed_after_use_but_not_while_a_key_is_held(monkeypatch):
    closed = []

    class _Keyboard:
        def set_keymap(self, text): pass
        def key(self, code, pressed): pass
        def modifiers(self, *args): pass
        def close(self): closed.append(True)

    wk.reset()
    monkeypatch.setattr(wk, "_VirtualKeyboard", _Keyboard)
    wk.type_text("a")
    assert len(closed) == 1
    wk.key_down([], "a")
    wk.press_combo([], "b")  # must not let go of "a"
    assert len(closed) == 1
    wk.key_up([], "a")
    assert len(closed) == 2
    assert wk._keyboard is None
