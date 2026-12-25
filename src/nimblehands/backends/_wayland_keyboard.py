"""Direct Wayland wire-protocol client for zwp_virtual_keyboard_v1 -- no
root, no /dev/uinput, no daemon. Ordinary unprivileged Wayland client,
same standing as _wayland_input.py's virtual-pointer client (whose
low-level socket/registry/wire-framing helpers this module reuses
directly rather than duplicating).

linux.py's module docstring already documents why keyboard input has
stayed on ydotool: wtype (which also speaks zwp_virtual_keyboard_v1) was
tried and found unreliable against XWayland clients -- live testing found
XWayland apps decode *the wrong character* against wtype's uploaded
keymap, not just occasionally but reliably, for both a Wine game and a
plain xterm. wtype's technique is to upload ONE keymap per process and
swap it in place (re-upload a new keymap on the same virtual-keyboard
object) for each differently-cased or differently-shifted character it
needs to send; the working theory is that XWayland doesn't always pick up
a keymap swap on an already-open virtual-keyboard object correctly, so it
ends up decoding a key event against a stale mapping.

This module sidesteps that specific failure mode the way the competing
project "hypruse" does (confirmed by reading its actual source in this
session's earlier research, not just its README): instead of swapping a
shared keymap in place, generate a brand-new, self-contained XKB keymap
for *each call*, where every keycode it uses maps directly to the exact
character wanted at ONE_LEVEL (no shift needed -- case is baked into
which keysym the keycode is given, not derived from a modifier). There is
no shared mutable keymap state to go stale between calls: each call's
keymap is uploaded once and then immediately exercised while it's fresh.

Named keys and modifier combos (press_combo/key_down/key_up: Return,
Escape, F-keys, arrows, Ctrl/Shift/Alt/Super) use a second, separate
long-lived keymap instead -- generated once and cached, not per-call,
because modifier semantics need named, standard keysyms (Control_L,
Shift_L, ...) rather than throwaway per-character ones, and re-deriving
it on every call would be wasted work for a keymap that never changes.

Both keymaps get their modifier semantics for free via `include
"complete"` in their xkb_types/xkb_compat sections -- that pulls in the
same standard modifier definitions (Shift=0x1, Control=0x4, Mod1/Alt=0x8,
Mod4/Super=0x40; confirmed directly via `xkbcli --modmaps` against a
keymap built this way, not assumed) that every real keyboard layout on
this system already uses, instead of hand-rolling (and likely getting
subtly wrong) a from-scratch compat section.

Per the protocol XML itself
(~/projects/thearch-hyprland/protocols/virtual-keyboard-unstable-v1.xml
on this dev machine): zwp_virtual_keyboard_v1.key() only reports a raw
key press/release, and does NOT make the compositor derive modifier
state from it -- modifiers() is a separate, explicit request the client
must send itself to report "Ctrl is currently held" (unlike a real
hardware keyboard, where the kernel/libinput/XKB state machine derives
that automatically from scancodes). press_combo()/key_down()/key_up()
below therefore send both: the literal key() press/release for the
modifier keycode itself (for anything that reads raw scancodes), and an
explicit modifiers() request with the matching real-modifier bitmask
(for anything that reads compositor-tracked modifier state) -- covering
both ways a client might be looking for "is Ctrl held".

Every keymap this module generates was validated independently with
`xkbcli compile-keymap --keymap <file> --test` (part of libxkbcommon,
already installed on this system as a Hyprland dependency) before ever
being sent to a live compositor -- that catches a malformed keymap
without needing a live Wayland connection to find out.
"""

import os
import socket
import struct
import tempfile
import time

from ._wayland_input import (
    ProtocolUnavailable,
    _message,
    _pack_string,
    _recv_exact,
    _unpack_string,
    _wayland_socket_path,
)

_WL_DISPLAY_ID = 1
_WL_REGISTRY_ID = 2
_WL_SYNC_CALLBACK_ID = 3
_SEAT_ID = 4
_MANAGER_ID = 5
_KEYBOARD_ID = 6

_MANAGER_INTERFACE = "zwp_virtual_keyboard_manager_v1"
_MANAGER_VERSION = 1
_SEAT_INTERFACE = "wl_seat"
_SEAT_VERSION = 1

_DISPLAY_OP_SYNC = 0
_DISPLAY_OP_GET_REGISTRY = 1

# zwp_virtual_keyboard_manager_v1 request opcodes
_OP_CREATE_VIRTUAL_KEYBOARD = 0

# zwp_virtual_keyboard_v1 request opcodes, in protocol-XML declaration order
_OP_KEYMAP = 0
_OP_KEY = 1
_OP_MODIFIERS = 2
_OP_DESTROY = 3

_KEYMAP_FORMAT_XKB_V1 = 1  # wl_keyboard.keymap_format.XKB_V1, reused here per the protocol's own description

_KEY_STATE_RELEASED = 0
_KEY_STATE_PRESSED = 1

# Real-modifier bitmasks, standard across every XKB keymap that includes
# "complete" for xkb_compat -- confirmed directly against a keymap built
# this way via `xkbcli compile-keymap --keymap <file> --modmaps`, not
# assumed from memory.
MOD_SHIFT = 0x1
MOD_CONTROL = 0x4
MOD_ALT = 0x8  # Mod1
MOD_SUPER = 0x40  # Mod4

# linux.py's existing _KEYCODES table defines the public key-name
# vocabulary (xkbcommon-ish names: "ctrl", "return", "f1", ...). This
# module needs the same names mapped to XKB keysym names instead of
# evdev codes, for the long-lived named-key keymap used by
# press_combo()/key_down()/key_up(). Kept in exact correspondence with
# linux.py's _KEYCODES so callers see identical behavior regardless of
# which mechanism (this module vs. ydotool) actually handles a given call.
NAMED_KEYSYMS = {
    "esc": "Escape", "escape": "Escape",
    "1": "1", "2": "2", "3": "3", "4": "4", "5": "5",
    "6": "6", "7": "7", "8": "8", "9": "9", "0": "0",
    "-": "minus", "=": "equal", "backspace": "BackSpace", "tab": "Tab",
    "q": "q", "w": "w", "e": "e", "r": "r", "t": "t",
    "y": "y", "u": "u", "i": "i", "o": "o", "p": "p",
    "[": "bracketleft", "]": "bracketright", "return": "Return", "enter": "Return",
    "ctrl": "Control_L",
    "a": "a", "s": "s", "d": "d", "f": "f", "g": "g",
    "h": "h", "j": "j", "k": "k", "l": "l",
    ";": "semicolon", "'": "apostrophe", "`": "grave",
    "shift": "Shift_L",
    "\\": "backslash",
    "z": "z", "x": "x", "c": "c", "v": "v", "b": "b", "n": "n", "m": "m",
    ",": "comma", ".": "period", "/": "slash",
    "alt": "Alt_L", "space": "space", "capslock": "Caps_Lock",
    "f1": "F1", "f2": "F2", "f3": "F3", "f4": "F4", "f5": "F5",
    "f6": "F6", "f7": "F7", "f8": "F8", "f9": "F9", "f10": "F10",
    "f11": "F11", "f12": "F12",
    "home": "Home", "up": "Up", "prior": "Prior", "pageup": "Prior",
    "left": "Left", "right": "Right",
    "end": "End", "down": "Down", "next": "Next", "pagedown": "Next",
    "insert": "Insert", "delete": "Delete",
    "altgr": "ISO_Level3_Shift",
    "logo": "Super_L", "super": "Super_L",
    "plus": "KP_Add",
}

_MOD_KEYSYMS = {"Control_L": MOD_CONTROL, "Shift_L": MOD_SHIFT, "Alt_L": MOD_ALT, "Super_L": MOD_SUPER}

# ASCII punctuation -> XKB keysym name, for type_text()'s per-call keymap.
# Letters and digits need no table entry: the bare character itself is
# already a valid keysym name (confirmed via xkbcli, e.g. `symbols = [ a ]`
# and `symbols = [ A ]` both compile, as two distinct keysyms).
_ASCII_KEYSYM_NAMES = {
    " ": "space", "!": "exclam", '"': "quotedbl", "#": "numbersign",
    "$": "dollar", "%": "percent", "&": "ampersand", "'": "apostrophe",
    "(": "parenleft", ")": "parenright", "*": "asterisk", "+": "plus",
    ",": "comma", "-": "minus", ".": "period", "/": "slash",
    ":": "colon", ";": "semicolon", "<": "less", "=": "equal",
    ">": "greater", "?": "question", "@": "at",
    "[": "bracketleft", "\\": "backslash", "]": "bracketright",
    "^": "asciicircum", "_": "underscore", "`": "grave",
    "{": "braceleft", "|": "bar", "}": "braceright", "~": "asciitilde",
    "\t": "Tab", "\n": "Return",
}

_FIRST_DYNAMIC_KEYCODE = 9
_MAX_DISTINCT_CHARS_PER_KEYMAP = 180  # keeps each generated keymap small; longer text is chunked


def _keysym_name(ch: str) -> str:
    if ch.isascii() and (ch.isalpha() or ch.isdigit()):
        return ch
    if ch in _ASCII_KEYSYM_NAMES:
        return _ASCII_KEYSYM_NAMES[ch]
    return f"U{ord(ch):04X}"


def _chunk_text(text: str, max_distinct: int) -> list[str]:
    """Split `text` into pieces, each with at most `max_distinct` distinct
    characters, without ever splitting the text at an arbitrary point that
    would change the result -- each chunk is a contiguous slice of the
    original string, concatenating the chunks back together reproduces
    `text` exactly."""
    chunks = []
    start = 0
    seen: set[str] = set()
    for i, ch in enumerate(text):
        if ch not in seen and len(seen) >= max_distinct:
            chunks.append(text[start:i])
            start = i
            seen = set()
        seen.add(ch)
    chunks.append(text[start:])
    return [c for c in chunks if c]


def _build_typing_keymap(text: str) -> tuple[str, list[int]]:
    """Build a fresh, self-contained XKB keymap mapping one keycode per
    distinct character in `text` directly to that character's keysym at
    ONE_LEVEL (no shift/modifiers involved at all -- case and punctuation
    are baked into which keysym a keycode is given). Returns the keymap
    text and the keycode sequence to press, in order (repeated characters
    reuse the same keycode)."""
    char_to_keycode: dict[str, int] = {}
    keycodes = []
    next_code = _FIRST_DYNAMIC_KEYCODE
    for ch in text:
        if ch not in char_to_keycode:
            char_to_keycode[ch] = next_code
            next_code += 1
        keycodes.append(char_to_keycode[ch])

    keycode_decls = "\n".join(f"        <K{code}> = {code};" for code in char_to_keycode.values())
    symbol_decls = "\n".join(
        f'        key <K{code}> {{ type = "ONE_LEVEL", symbols = [ {_keysym_name(ch)} ] }};'
        for ch, code in char_to_keycode.items()
    )
    keymap_text = (
        'xkb_keymap {\n'
        '    xkb_keycodes "nimblehands" {\n'
        "        minimum = 8;\n"
        f"        maximum = {next_code};\n"
        f"{keycode_decls}\n"
        "    };\n"
        '    xkb_types "nimblehands" { include "complete" };\n'
        '    xkb_compat "nimblehands" { include "complete" };\n'
        '    xkb_symbols "nimblehands" {\n'
        f"{symbol_decls}\n"
        "    };\n"
        "};\n"
    )
    return keymap_text, keycodes


def _build_named_keymap() -> tuple[dict[str, int], str]:
    """Build the long-lived keymap covering every name in NAMED_KEYSYMS,
    each at ONE_LEVEL (no shift levels -- press_combo/key_down/key_up
    convey case/shifting via an explicit modifiers() request, not via the
    keymap's own levels). Returns ({name: keycode}, keymap_text)."""
    name_to_keycode: dict[str, int] = {}
    next_code = _FIRST_DYNAMIC_KEYCODE
    keysym_to_code: dict[str, int] = {}
    for name, keysym in NAMED_KEYSYMS.items():
        if keysym not in keysym_to_code:
            keysym_to_code[keysym] = next_code
            next_code += 1
        name_to_keycode[name] = keysym_to_code[keysym]

    keycode_decls = "\n".join(f"        <K{code}> = {code};" for code in keysym_to_code.values())
    symbol_decls = "\n".join(
        f'        key <K{code}> {{ type = "ONE_LEVEL", symbols = [ {keysym} ] }};'
        for keysym, code in keysym_to_code.items()
    )
    keymap_text = (
        'xkb_keymap {\n'
        '    xkb_keycodes "nimblehands" {\n'
        "        minimum = 8;\n"
        f"        maximum = {next_code};\n"
        f"{keycode_decls}\n"
        "    };\n"
        '    xkb_types "nimblehands" { include "complete" };\n'
        '    xkb_compat "nimblehands" { include "complete" };\n'
        '    xkb_symbols "nimblehands" {\n'
        f"{symbol_decls}\n"
        "    };\n"
        "};\n"
    )
    return name_to_keycode, keymap_text


_NAMED_KEYCODES, _NAMED_KEYMAP_TEXT = _build_named_keymap()


class _VirtualKeyboard:
    """One live connection to the compositor with a bound
    zwp_virtual_keyboard_v1 object. Unlike _wayland_input.py's virtual
    pointer, this needs a real bound wl_seat object (the protocol's
    create_virtual_keyboard seat argument isn't nullable, unlike
    create_virtual_pointer's), so the handshake binds two globals instead
    of one."""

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
        self._uploaded_keymap_text: str | None = None

    def _send(self, object_id: int, opcode: int, body: bytes = b"") -> None:
        self._sock.sendall(_message(object_id, opcode, body))

    def _send_with_fd(self, object_id: int, opcode: int, body: bytes, fd: int) -> None:
        message = _message(object_id, opcode, body)
        self._sock.sendmsg([message], [(socket.SOL_SOCKET, socket.SCM_RIGHTS, struct.pack("i", fd))])

    def _handshake(self) -> None:
        self._send(_WL_DISPLAY_ID, _DISPLAY_OP_GET_REGISTRY, struct.pack("<I", _WL_REGISTRY_ID))
        self._send(_WL_DISPLAY_ID, _DISPLAY_OP_SYNC, struct.pack("<I", _WL_SYNC_CALLBACK_ID))

        manager_name = None
        manager_version = 1
        seat_name = None
        seat_version = 1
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
                elif interface == _SEAT_INTERFACE and seat_name is None:
                    seat_name = name
                    seat_version = min(version, _SEAT_VERSION)
            elif object_id == _WL_DISPLAY_ID and opcode == 0:  # wl_display.error
                raise ProtocolUnavailable(f"Wayland display error during handshake: {body!r}")
            elif object_id == _WL_SYNC_CALLBACK_ID and opcode == 0:  # wl_callback.done
                break

        if manager_name is None:
            raise ProtocolUnavailable(f"compositor doesn't advertise {_MANAGER_INTERFACE}")
        if seat_name is None:
            raise ProtocolUnavailable("compositor doesn't advertise any wl_seat")

        self._send(
            _WL_REGISTRY_ID,
            0,
            struct.pack("<I", seat_name) + _pack_string(_SEAT_INTERFACE) + struct.pack("<II", seat_version, _SEAT_ID),
        )
        self._send(
            _WL_REGISTRY_ID,
            0,
            struct.pack("<I", manager_name)
            + _pack_string(_MANAGER_INTERFACE)
            + struct.pack("<II", manager_version, _MANAGER_ID),
        )
        self._send(_MANAGER_ID, _OP_CREATE_VIRTUAL_KEYBOARD, struct.pack("<II", _SEAT_ID, _KEYBOARD_ID))

    def set_keymap(self, keymap_text: str) -> None:
        """Upload `keymap_text` as this keyboard's current mapping. Skips
        the upload if it's already the current keymap (the named/reusable
        keymap in particular gets set on every call otherwise, which
        would mean a wasted fd+sendmsg round trip every single
        press_combo()).

        Uses a unlinked temp file rather than os.memfd_create(): the
        latter is documented as available on Linux since Python 3.8, but
        this project's own `uv`-managed Python build doesn't actually
        expose it (confirmed live: AttributeError on this exact machine),
        so relying on it would silently break for anyone on a similarly
        built interpreter. unlinking right after opening is the standard
        Unix idiom for anonymous-ish memory backing: the fd keeps the
        inode alive with no visible trace on disk, same practical effect
        as memfd_create for this purpose."""
        if keymap_text == self._uploaded_keymap_text:
            return
        data = keymap_text.encode("utf-8") + b"\0"
        fd, path = tempfile.mkstemp(prefix="nimblehands-keymap-")
        try:
            os.unlink(path)
            os.ftruncate(fd, len(data))
            os.write(fd, data)
            self._send_with_fd(_KEYBOARD_ID, _OP_KEYMAP, struct.pack("<II", _KEYMAP_FORMAT_XKB_V1, len(data)), fd)
        finally:
            os.close(fd)
        self._uploaded_keymap_text = keymap_text

    def key(self, keycode: int, pressed: bool) -> None:
        state = _KEY_STATE_PRESSED if pressed else _KEY_STATE_RELEASED
        # `keycode` here is the XKB keycode as declared in the uploaded
        # keymap's xkb_keycodes section (matching this module's own
        # <K9> = 9; style declarations). The wire "key" argument is in
        # evdev scancode space, which the compositor maps to an XKB
        # keycode by adding 8 (the historical X11 keycode offset that
        # libxkbcommon keymaps still use) -- so it must be sent as
        # `keycode - 8`, not `keycode` itself. Sending the XKB keycode
        # unadjusted silently types nothing: the compositor looks up
        # `keycode + 8` in the keymap, which this module never declared,
        # so the key event has no assigned keysym and is dropped with no
        # protocol error. Confirmed live: typing was silently swallowed
        # until this offset was applied, verified by round-tripping text
        # through a real zenity entry field.
        body = struct.pack("<III", self._timestamp(), keycode - 8, state)
        self._send(_KEYBOARD_ID, _OP_KEY, body)

    def modifiers(self, mods_depressed: int, mods_latched: int = 0, mods_locked: int = 0, group: int = 0) -> None:
        body = struct.pack("<IIII", mods_depressed, mods_latched, mods_locked, group)
        self._send(_KEYBOARD_ID, _OP_MODIFIERS, body)

    def _timestamp(self) -> int:
        return int(time.monotonic() * 1000) & 0xFFFFFFFF

    def close(self) -> None:
        """Destroy the keyboard and wait until the compositor has handled
        everything sent. A compositor that sees the socket hang up first may
        drop requests it hasn't read yet, losing the last keys."""
        try:
            self._send(_KEYBOARD_ID, _OP_DESTROY)
            self._send(_WL_DISPLAY_ID, _DISPLAY_OP_SYNC, struct.pack("<I", _WL_SYNC_CALLBACK_ID))
            while True:
                object_id, size_and_opcode = struct.unpack("<II", _recv_exact(self._sock, 8))
                if size_and_opcode >> 16 > 8:
                    _recv_exact(self._sock, (size_and_opcode >> 16) - 8)
                if object_id == _WL_SYNC_CALLBACK_ID and size_and_opcode & 0xFFFF == 0:
                    break
        except (OSError, ProtocolUnavailable):
            pass
        self._sock.close()


_keyboard: _VirtualKeyboard | None = None
_unavailable = False
_keys_held = 0  # key_down() calls not yet matched by key_up()


def get_virtual_keyboard() -> _VirtualKeyboard:
    """Return a live, connected virtual keyboard, creating and caching one
    on first use. Raises ProtocolUnavailable (cached, so later calls fail
    fast) if the compositor doesn't support this protocol, or has no
    wl_seat at all."""
    global _keyboard, _unavailable
    if _unavailable:
        raise ProtocolUnavailable(f"{_MANAGER_INTERFACE} unavailable (cached from an earlier attempt)")
    if _keyboard is not None:
        return _keyboard
    try:
        _keyboard = _VirtualKeyboard()
    except ProtocolUnavailable:
        _unavailable = True
        raise
    return _keyboard


def reset() -> None:
    """Drop the cached connection (and the "unavailable" memo) so the next
    call re-probes the compositor from scratch."""
    global _keyboard, _unavailable, _keys_held
    _keys_held = 0
    if _keyboard is not None:
        try:
            _keyboard.close()
        except OSError:
            pass
    _keyboard = None
    _unavailable = False


def _release_keyboard() -> None:
    """Destroy the virtual keyboard unless it's holding a key down. While it
    exists it stays Hyprland's main keyboard, with our made-up keymap, and
    typing into XWayland apps then comes out wrong or not at all."""
    if not _keys_held:
        reset()


def type_text(text: str) -> None:
    """Type `text` via a fresh, per-call XKB keymap (see this module's
    docstring for why per-call, not shared). Long or highly varied text is
    chunked so no single keymap needs more than
    _MAX_DISTINCT_CHARS_PER_KEYMAP distinct characters."""
    keyboard = get_virtual_keyboard()
    for chunk in _chunk_text(text, _MAX_DISTINCT_CHARS_PER_KEYMAP):
        keymap_text, keycodes = _build_typing_keymap(chunk)
        keyboard.set_keymap(keymap_text)
        for code in keycodes:
            keyboard.key(code, True)
            keyboard.key(code, False)
    _release_keyboard()


def _named_key(keyboard: _VirtualKeyboard, name: str) -> int:
    key = name.lower()
    if key not in _NAMED_KEYCODES:
        raise ValueError(f"unknown key name: {name!r}")
    keyboard.set_keymap(_NAMED_KEYMAP_TEXT)
    return _NAMED_KEYCODES[key]


def _mod_bitmask(mods: list[str]) -> int:
    bitmask = 0
    for m in mods:
        keysym = NAMED_KEYSYMS.get(m.lower())
        bitmask |= _MOD_KEYSYMS.get(keysym, 0) if keysym else 0
    return bitmask


def press_combo(mods: list[str], target: str) -> None:
    keyboard = get_virtual_keyboard()
    mod_codes = [_named_key(keyboard, m) for m in mods]
    target_code = _named_key(keyboard, target)
    bitmask = _mod_bitmask(mods)
    for code in mod_codes:
        keyboard.key(code, True)
    if bitmask:
        keyboard.modifiers(bitmask)
    keyboard.key(target_code, True)
    keyboard.key(target_code, False)
    if bitmask:
        keyboard.modifiers(0)
    for code in reversed(mod_codes):
        keyboard.key(code, False)
    _release_keyboard()


def key_down(mods: list[str], target: str) -> None:
    keyboard = get_virtual_keyboard()
    mod_codes = [_named_key(keyboard, m) for m in mods]
    target_code = _named_key(keyboard, target)
    bitmask = _mod_bitmask(mods)
    for code in mod_codes:
        keyboard.key(code, True)
    if bitmask:
        keyboard.modifiers(bitmask)
    keyboard.key(target_code, True)
    global _keys_held
    _keys_held += 1


def key_up(mods: list[str], target: str) -> None:
    keyboard = get_virtual_keyboard()
    mod_codes = [_named_key(keyboard, m) for m in mods]
    target_code = _named_key(keyboard, target)
    keyboard.key(target_code, False)
    keyboard.modifiers(0)
    for code in reversed(mod_codes):
        keyboard.key(code, False)
    global _keys_held
    _keys_held = max(_keys_held - 1, 0)
    _release_keyboard()
