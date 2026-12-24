"""Unit tests for backends/_wayland_input.py.

None of these touch a real Wayland socket: the wire-format helpers are
tested directly, and the handshake/request-sending logic is tested against
a `_FakeSocket` that records sendall() calls and serves recv() from a
pre-scripted byte stream, standing in for a compositor's responses.
"""

import socket
import struct

import pytest

from claudehands.backends import _wayland_input as wi

# This module is only ever used from linux.py, so it's fine for its real
# constructor (which opens an AF_UNIX socket) to be untestable on a
# platform without that address family -- confirmed missing on the
# windows-latest CI runner's Python (`socket` has no `AF_UNIX` attribute
# there). _bare_pointer() below bypasses __init__ entirely for the
# button()/axis() tests, so only the handshake tests that call the real
# constructor need this guard.
_NEEDS_AF_UNIX = pytest.mark.skipif(
    not hasattr(socket, "AF_UNIX"), reason="this platform's socket module has no AF_UNIX"
)

# -- wire-format helpers --------------------------------------------------------


def test_pack_unpack_string_roundtrip():
    packed = wi._pack_string("zwlr_virtual_pointer_manager_v1")
    text, rest = wi._unpack_string(packed)
    assert text == "zwlr_virtual_pointer_manager_v1"
    assert rest == b""


def test_pack_string_pads_to_four_byte_boundary():
    packed = wi._pack_string("ab")  # "ab\0" = 3 bytes -> padded to 4
    assert len(packed) % 4 == 0
    text, rest = wi._unpack_string(packed)
    assert text == "ab"
    assert rest == b""


def test_pack_string_empty_string():
    packed = wi._pack_string("")
    text, rest = wi._unpack_string(packed)
    assert text == ""
    assert rest == b""


def test_to_fixed_encodes_24_8_fixed_point():
    assert wi._to_fixed(1.0) == 256
    assert wi._to_fixed(-1.0) == -256
    assert wi._to_fixed(0.5) == 128
    assert wi._to_fixed(0) == 0


def test_message_header_encodes_object_id_size_and_opcode():
    msg = wi._message(7, 3, b"\x01\x02\x03\x04")
    object_id, size_and_opcode = struct.unpack("<II", msg[:8])
    assert object_id == 7
    assert size_and_opcode >> 16 == 12  # 8-byte header + 4-byte body
    assert size_and_opcode & 0xFFFF == 3
    assert msg[8:] == b"\x01\x02\x03\x04"


def test_message_with_no_body():
    msg = wi._message(5, 4)
    assert len(msg) == 8
    object_id, size_and_opcode = struct.unpack("<II", msg)
    assert object_id == 5
    assert size_and_opcode >> 16 == 8
    assert size_and_opcode & 0xFFFF == 4


# -- handshake --------------------------------------------------------------------


class _FakeSocket:
    """Stands in for a real AF_UNIX socket: records every sendall() call
    and serves recv() from a pre-scripted byte stream, so the handshake
    can be exercised without a real Wayland compositor."""

    def __init__(self, recv_stream: bytes = b""):
        self.sent: list[bytes] = []
        self._buf = recv_stream
        self.closed = False

    def settimeout(self, _):
        pass

    def connect(self, _):
        pass

    def sendall(self, data: bytes) -> None:
        self.sent.append(data)

    def recv(self, n: int) -> bytes:
        chunk, self._buf = self._buf[:n], self._buf[n:]
        return chunk

    def close(self):
        self.closed = True


def _global_event(name: int, interface: str, version: int) -> bytes:
    body = struct.pack("<I", name) + wi._pack_string(interface) + struct.pack("<I", version)
    return wi._message(wi._WL_REGISTRY_ID, 0, body)


def _callback_done_event() -> bytes:
    return wi._message(wi._WL_SYNC_CALLBACK_ID, 0, struct.pack("<I", 0))


def _patch_socket(monkeypatch, fake_sock):
    monkeypatch.setattr(wi.socket, "socket", lambda *a, **kw: fake_sock)
    monkeypatch.setattr(wi, "_wayland_socket_path", lambda: "/fake/wayland-socket")


@_NEEDS_AF_UNIX
def test_handshake_binds_manager_when_compositor_advertises_it(monkeypatch):
    stream = (
        _global_event(42, wi._MANAGER_INTERFACE, 2) + _global_event(99, "wl_seat", 7) + _callback_done_event()
    )
    fake_sock = _FakeSocket(stream)
    _patch_socket(monkeypatch, fake_sock)

    wi._VirtualPointer()

    sent = b"".join(fake_sock.sent)
    assert struct.pack("<I", 42) in sent  # bound the right registry name
    assert wi._MANAGER_INTERFACE.encode() in sent


@_NEEDS_AF_UNIX
def test_handshake_raises_protocol_unavailable_when_manager_not_advertised(monkeypatch):
    stream = _global_event(99, "wl_seat", 7) + _callback_done_event()
    fake_sock = _FakeSocket(stream)
    _patch_socket(monkeypatch, fake_sock)

    with pytest.raises(wi.ProtocolUnavailable):
        wi._VirtualPointer()
    assert fake_sock.closed


@_NEEDS_AF_UNIX
def test_handshake_raises_protocol_unavailable_on_connect_failure(monkeypatch):
    class _RefusingSocket(_FakeSocket):
        def connect(self, _):
            raise OSError("no such file or directory")

    fake_sock = _RefusingSocket()
    _patch_socket(monkeypatch, fake_sock)

    with pytest.raises(wi.ProtocolUnavailable):
        wi._VirtualPointer()


# -- button / axis requests --------------------------------------------------------


def _bare_pointer(fake_sock: _FakeSocket) -> "wi._VirtualPointer":
    """A _VirtualPointer with its handshake skipped -- these tests only
    care about what button()/axis() send, not how the connection was set up."""
    pointer = wi._VirtualPointer.__new__(wi._VirtualPointer)
    pointer._sock = fake_sock
    return pointer


def test_button_sends_button_and_frame_requests():
    fake_sock = _FakeSocket()
    pointer = _bare_pointer(fake_sock)
    pointer.button("left", True)

    assert len(fake_sock.sent) == 2
    _, size_and_opcode = struct.unpack("<II", fake_sock.sent[0][:8])
    assert size_and_opcode & 0xFFFF == wi._OP_BUTTON
    _, button_code, state = struct.unpack_from("<III", fake_sock.sent[0], 8)
    assert button_code == 0x110  # BTN_LEFT
    assert state == wi._BUTTON_STATE_PRESSED

    _, size_and_opcode = struct.unpack("<II", fake_sock.sent[1][:8])
    assert size_and_opcode & 0xFFFF == wi._OP_FRAME


def test_button_release_sends_released_state():
    fake_sock = _FakeSocket()
    pointer = _bare_pointer(fake_sock)
    pointer.button("right", False)

    _, button_code, state = struct.unpack_from("<III", fake_sock.sent[0], 8)
    assert button_code == 0x111  # BTN_RIGHT
    assert state == wi._BUTTON_STATE_RELEASED


def test_button_rejects_unknown_name():
    pointer = _bare_pointer(_FakeSocket())
    with pytest.raises(ValueError):
        pointer.button("nonsense", True)


def test_axis_sends_one_request_per_nonzero_axis_plus_frame():
    fake_sock = _FakeSocket()
    pointer = _bare_pointer(fake_sock)
    pointer.axis(vertical=-30, horizontal=0)

    assert len(fake_sock.sent) == 2  # one axis request (vertical only) + frame
    _, size_and_opcode = struct.unpack("<II", fake_sock.sent[0][:8])
    assert size_and_opcode & 0xFFFF == wi._OP_AXIS
    _, axis, value = struct.unpack_from("<IIi", fake_sock.sent[0], 8)
    assert axis == wi._AXIS_VERTICAL_SCROLL
    assert value == wi._to_fixed(-30)


def test_axis_sends_both_requests_when_both_nonzero():
    fake_sock = _FakeSocket()
    pointer = _bare_pointer(fake_sock)
    pointer.axis(vertical=10, horizontal=20)
    assert len(fake_sock.sent) == 3  # vertical + horizontal + one shared frame


def test_axis_sends_nothing_but_frame_when_both_zero():
    fake_sock = _FakeSocket()
    pointer = _bare_pointer(fake_sock)
    pointer.axis()
    assert len(fake_sock.sent) == 1  # just the frame


# -- get_virtual_pointer() caching --------------------------------------------------


def test_get_virtual_pointer_caches_unavailable_result(monkeypatch):
    wi.reset()
    attempts = {"n": 0}

    def flaky_init(self):
        attempts["n"] += 1
        raise wi.ProtocolUnavailable("nope")

    monkeypatch.setattr(wi._VirtualPointer, "__init__", flaky_init)

    with pytest.raises(wi.ProtocolUnavailable):
        wi.get_virtual_pointer()
    with pytest.raises(wi.ProtocolUnavailable):
        wi.get_virtual_pointer()

    assert attempts["n"] == 1  # second call used the cached "unavailable" memo
    wi.reset()


def test_get_virtual_pointer_caches_the_connection(monkeypatch):
    wi.reset()
    created = {"n": 0}

    def fake_init(self):
        created["n"] += 1
        self._sock = _FakeSocket()

    monkeypatch.setattr(wi._VirtualPointer, "__init__", fake_init)

    first = wi.get_virtual_pointer()
    second = wi.get_virtual_pointer()

    assert first is second
    assert created["n"] == 1
    wi.reset()


def test_reset_clears_cache_so_next_call_reconnects(monkeypatch):
    wi.reset()
    created = {"n": 0}

    def fake_init(self):
        created["n"] += 1
        self._sock = _FakeSocket()

    monkeypatch.setattr(wi._VirtualPointer, "__init__", fake_init)

    wi.get_virtual_pointer()
    wi.reset()
    wi.get_virtual_pointer()

    assert created["n"] == 2
    wi.reset()
