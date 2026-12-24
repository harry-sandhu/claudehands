"""Direct Wayland wire-protocol client for zwlr_virtual_pointer_v1 button
and scroll-axis events -- no root, no /dev/uinput, no daemon. This is an
ordinary unprivileged Wayland client (the same standing as `wlrctl`, which
linux.py already shells out to for scroll), implemented with nothing but
stdlib `socket`/`struct` rather than a third-party Wayland binding, the
same dependency-free approach the competing project "hypruse" uses (its
source was read directly to confirm this, not just its README).

Scope is deliberately narrow: button press/release and axis (scroll)
events only. Absolute cursor positioning stays on Hyprland's own
`movecursor` dispatch (linux.py's move_mouse()) -- that path is already
root-free and is the single authority for Hyprland's own cursor state
(see the comment above move_mouse() in linux.py for why going through
hyprctl matters there). Keyboard input stays on ydotool entirely: this
project already tried the keyboard half of this approach (wtype, which
uses the sibling virtual-keyboard protocol) and found it unreliable
against XWayland clients -- see linux.py's module docstring. Replacing
keyboard input the same way this module replaces mouse buttons would need
its own independent live-testing effort, not a copy of this file.

Protocol opcodes below come from reading
wlr-virtual-pointer-unstable-v1.xml directly (not from memory/guesswork),
found on this dev machine at
~/projects/thearch-hyprland/protocols/wlr-virtual-pointer-unstable-v1.xml.
wl_display/wl_registry/wl_callback opcodes are core Wayland, stable since
Wayland 1.0.
"""

import os
import socket
import struct
import time

_WL_DISPLAY_ID = 1
_WL_REGISTRY_ID = 2
_WL_SYNC_CALLBACK_ID = 3
_MANAGER_ID = 4
_POINTER_ID = 5

_MANAGER_INTERFACE = "zwlr_virtual_pointer_manager_v1"
_MANAGER_VERSION = 2  # highest version this module speaks; capped against whatever the compositor advertises

# wl_display request opcodes (core Wayland: sync=0, get_registry=1)
_DISPLAY_OP_SYNC = 0
_DISPLAY_OP_GET_REGISTRY = 1

# zwlr_virtual_pointer_v1 request opcodes, in the order the protocol XML
# defines them (Wayland assigns opcodes by request-declaration order).
_OP_MOTION = 0
_OP_BUTTON = 2
_OP_AXIS = 3
_OP_FRAME = 4
_OP_DESTROY = 8

# zwlr_virtual_pointer_manager_v1 request opcodes
_OP_CREATE_VIRTUAL_POINTER = 0

# wl_pointer.button_state enum (core Wayland)
_BUTTON_STATE_RELEASED = 0
_BUTTON_STATE_PRESSED = 1

# wl_pointer.axis enum (core Wayland)
_AXIS_VERTICAL_SCROLL = 0
_AXIS_HORIZONTAL_SCROLL = 1

# Linux evdev button codes (see /usr/include/linux/input-event-codes.h) --
# what zwlr_virtual_pointer_v1.button expects, the same codes a real mouse
# driver reports, not something this protocol invents.
_BUTTON_CODES = {"left": 0x110, "right": 0x111, "middle": 0x112}


class ProtocolUnavailable(RuntimeError):
    """The compositor doesn't advertise zwlr_virtual_pointer_manager_v1, the
    Wayland socket couldn't be reached, or the handshake otherwise failed.
    Callers should fall back to ydotool."""


def _pack_string(s: str) -> bytes:
    data = s.encode("utf-8") + b"\0"
    padded_len = (len(data) + 3) & ~3
    return struct.pack("<I", len(data)) + data.ljust(padded_len, b"\0")


def _unpack_string(data: bytes) -> tuple[str, bytes]:
    (length,) = struct.unpack_from("<I", data, 0)
    padded_len = (length + 3) & ~3
    raw = data[4 : 4 + length]
    text = raw[:-1].decode("utf-8") if length else ""
    return text, data[4 + padded_len :]


def _to_fixed(value: float) -> int:
    """Encode a float as Wayland's wl_fixed_t (24.8 signed fixed-point)."""
    return round(value * 256)


def _message(object_id: int, opcode: int, body: bytes = b"") -> bytes:
    size = 8 + len(body)
    return struct.pack("<II", object_id, (size << 16) | (opcode & 0xFFFF)) + body


def _recv_exact(sock: socket.socket, n: int) -> bytes:
    chunks = []
    remaining = n
    while remaining > 0:
        chunk = sock.recv(remaining)
        if not chunk:
            raise ProtocolUnavailable("Wayland socket closed unexpectedly during handshake")
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)


def _wayland_socket_path() -> str:
    runtime_dir = os.environ.get("XDG_RUNTIME_DIR")
    display = os.environ.get("WAYLAND_DISPLAY", "wayland-0")
    if display.startswith("/"):
        return display
    if not runtime_dir:
        raise ProtocolUnavailable("XDG_RUNTIME_DIR is not set -- can't locate the Wayland socket")
    return os.path.join(runtime_dir, display)


class _VirtualPointer:
    """One live connection to the compositor with a bound
    zwlr_virtual_pointer_v1 object, kept open for reuse across calls --
    an ordinary unprivileged Wayland client staying connected, same as any
    GUI app, not a special privilege. button()/axis() each send the
    request plus a frame() to commit it, per the protocol's own framing
    convention."""

    def __init__(self) -> None:
        self._sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self._sock.settimeout(5.0)
        try:
            self._sock.connect(_wayland_socket_path())
        except OSError as e:
            self._sock.close()
            raise ProtocolUnavailable(f"couldn't connect to the Wayland socket: {e}") from e
        try:
            self._handshake()
        except Exception:
            self._sock.close()
            raise

    def _send(self, object_id: int, opcode: int, body: bytes = b"") -> None:
        self._sock.sendall(_message(object_id, opcode, body))

    def _handshake(self) -> None:
        self._send(_WL_DISPLAY_ID, _DISPLAY_OP_GET_REGISTRY, struct.pack("<I", _WL_REGISTRY_ID))
        # wl_display.sync() is used purely as a roundtrip barrier: once its
        # "done" event arrives, every wl_registry.global event sent before
        # it has already been delivered too, since a single connection
        # processes messages strictly in order.
        self._send(_WL_DISPLAY_ID, _DISPLAY_OP_SYNC, struct.pack("<I", _WL_SYNC_CALLBACK_ID))

        manager_name = None
        manager_version = 1
        deadline = time.monotonic() + 5.0
        while True:
            if time.monotonic() > deadline:
                raise ProtocolUnavailable("timed out waiting for the Wayland registry roundtrip")
            header = _recv_exact(self._sock, 8)
            object_id, size_and_opcode = struct.unpack("<II", header)
            size = size_and_opcode >> 16
            opcode = size_and_opcode & 0xFFFF
            body = _recv_exact(self._sock, size - 8) if size > 8 else b""

            if object_id == _WL_REGISTRY_ID and opcode == 0:  # wl_registry.global
                (name,) = struct.unpack_from("<I", body, 0)
                interface, rest = _unpack_string(body[4:])
                (version,) = struct.unpack_from("<I", rest, 0)
                if interface == _MANAGER_INTERFACE:
                    manager_name = name
                    manager_version = min(version, _MANAGER_VERSION)
            elif object_id == _WL_DISPLAY_ID and opcode == 0:  # wl_display.error
                raise ProtocolUnavailable(f"Wayland display error during handshake: {body!r}")
            elif object_id == _WL_SYNC_CALLBACK_ID and opcode == 0:  # wl_callback.done
                break

        if manager_name is None:
            raise ProtocolUnavailable(f"compositor doesn't advertise {_MANAGER_INTERFACE}")

        # wl_registry.bind(name, interface, version, new_id) -- the one
        # "generic new_id" case in core Wayland: because wl_registry.bind's
        # new_id argument has no fixed interface in the protocol XML, the
        # wire format spells out the interface name/version explicitly
        # instead of only sending the bare object id, unlike every other
        # new_id argument in this module.
        bind_body = (
            struct.pack("<I", manager_name)
            + _pack_string(_MANAGER_INTERFACE)
            + struct.pack("<I", manager_version)
            + struct.pack("<I", _MANAGER_ID)
        )
        self._send(_WL_REGISTRY_ID, 0, bind_body)

        # zwlr_virtual_pointer_manager_v1.create_virtual_pointer(seat=null, id=pointer)
        self._send(_MANAGER_ID, _OP_CREATE_VIRTUAL_POINTER, struct.pack("<II", 0, _POINTER_ID))

    def _timestamp(self) -> int:
        return int(time.monotonic() * 1000) & 0xFFFFFFFF

    def button(self, name: str, pressed: bool) -> None:
        if name not in _BUTTON_CODES:
            raise ValueError(f"button must be one of {sorted(_BUTTON_CODES)}")
        state = _BUTTON_STATE_PRESSED if pressed else _BUTTON_STATE_RELEASED
        body = struct.pack("<III", self._timestamp(), _BUTTON_CODES[name], state)
        self._send(_POINTER_ID, _OP_BUTTON, body)
        self._send(_POINTER_ID, _OP_FRAME)

    def motion(self, dx: float, dy: float) -> None:
        body = struct.pack("<Iii", self._timestamp(), _to_fixed(dx), _to_fixed(dy))
        self._send(_POINTER_ID, _OP_MOTION, body)
        self._send(_POINTER_ID, _OP_FRAME)

    def axis(self, vertical: float = 0, horizontal: float = 0) -> None:
        if vertical:
            self._send(
                _POINTER_ID, _OP_AXIS, struct.pack("<IIi", self._timestamp(), _AXIS_VERTICAL_SCROLL, _to_fixed(vertical))
            )
        if horizontal:
            self._send(
                _POINTER_ID,
                _OP_AXIS,
                struct.pack("<IIi", self._timestamp(), _AXIS_HORIZONTAL_SCROLL, _to_fixed(horizontal)),
            )
        self._send(_POINTER_ID, _OP_FRAME)

    def close(self) -> None:
        try:
            self._send(_POINTER_ID, _OP_DESTROY)
        except OSError:
            pass
        self._sock.close()


_pointer: _VirtualPointer | None = None
_unavailable = False


def get_virtual_pointer() -> _VirtualPointer:
    """Return a live, connected virtual pointer, creating and caching one
    on first use. Raises ProtocolUnavailable (cached, so later calls fail
    fast instead of re-running the ~5s handshake/timeout every time) if the
    compositor doesn't support this protocol at all."""
    global _pointer, _unavailable
    if _unavailable:
        raise ProtocolUnavailable("zwlr_virtual_pointer_manager_v1 unavailable (cached from an earlier attempt)")
    if _pointer is not None:
        return _pointer
    try:
        _pointer = _VirtualPointer()
    except ProtocolUnavailable:
        _unavailable = True
        raise
    return _pointer


def reset() -> None:
    """Drop the cached connection (and the "unavailable" memo) so the next
    call re-probes the compositor from scratch. Used when a send fails on
    an existing connection -- the compositor may have restarted."""
    global _pointer, _unavailable
    if _pointer is not None:
        try:
            _pointer.close()
        except OSError:
            pass
    _pointer = None
    _unavailable = False
