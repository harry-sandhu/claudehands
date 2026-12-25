"""Typing into XWayland windows on Hyprland without root.

XWayland ignores the keymap a virtual keyboard uploads (see linux.py), but
Hyprland's `sendshortcut` dispatcher delivers a key as if it came from the
real keyboard, so the real keymap applies. libxkbcommon says which key and
modifiers produce each character on that keymap. Keys are named by number
(`code:N`), so no typed text ever reaches a hyprctl command line. The
approach follows the one the hypruse project uses.

Every function returns False without sending anything when it can't do the
whole job, and the caller falls back to ydotool.
"""

import ctypes
import ctypes.util
import functools
import json
import subprocess

_BATCH = 64
_MAIN_BLOCK_LAST_KEYCODE = 94  # <LSGT>; Escape through the letter and number rows
_X11_LAST_KEYCODE = 255
# Modifier combinations to try, simplest first, with their bits in a standard
# xkb keymap (Shift is modifier 0, Mod5 (AltGr) is modifier 7).
_LEVELS = (("", 0), ("SHIFT", 1), ("MOD5", 128), ("SHIFT MOD5", 129))
_MODS = {"shift": "SHIFT", "ctrl": "CTRL", "alt": "ALT", "logo": "SUPER", "super": "SUPER", "altgr": "MOD5"}
# Names key() accepts that aren't xkb keysym names.
_KEY_NAMES = {
    "return": "Return", "enter": "Return", "esc": "Escape", "escape": "Escape", "tab": "Tab",
    "backspace": "BackSpace", "delete": "Delete", "insert": "Insert", "home": "Home", "end": "End",
    "up": "Up", "down": "Down", "left": "Left", "right": "Right", "pageup": "Prior", "prior": "Prior",
    "pagedown": "Next", "next": "Next", "space": "space", "plus": "KP_Add", "-": "minus", "=": "equal",
    "[": "bracketleft", "]": "bracketright", ";": "semicolon", "'": "apostrophe", "`": "grave",
    "\\": "backslash", ",": "comma", ".": "period", "/": "slash",
    **{f"f{n}": f"F{n}" for n in range(1, 13)},
}


class _RuleNames(ctypes.Structure):
    _fields_ = [(n, ctypes.c_char_p) for n in ("rules", "model", "layout", "variant", "options")]


@functools.cache
def _xkb() -> ctypes.CDLL:
    lib = ctypes.CDLL(ctypes.util.find_library("xkbcommon") or "libxkbcommon.so.0")
    ptr, u32 = ctypes.c_void_p, ctypes.c_uint32
    for name, restype, argtypes in (
        ("xkb_context_new", ptr, [ctypes.c_int]),
        ("xkb_keymap_new_from_names", ptr, [ptr, ctypes.POINTER(_RuleNames), ctypes.c_int]),
        ("xkb_keymap_min_keycode", u32, [ptr]),
        ("xkb_keymap_max_keycode", u32, [ptr]),
        ("xkb_state_new", ptr, [ptr]),
        ("xkb_state_update_mask", ctypes.c_int, [ptr, u32, u32, u32, u32, u32, u32]),
        ("xkb_state_key_get_one_sym", u32, [ptr, u32]),
        ("xkb_state_unref", None, [ptr]),
        ("xkb_keysym_to_utf32", u32, [u32]),
        ("xkb_keysym_from_name", u32, [ctypes.c_char_p, ctypes.c_int]),
    ):
        function = getattr(lib, name)
        function.restype, function.argtypes = restype, argtypes
    return lib


@functools.cache
def _tables(names: tuple[str, str, str, str, str]) -> tuple[dict[str, tuple[str, int]], dict[int, int]]:
    """For the first layout of this keymap: character -> (mods, keycode), and
    unshifted keysym -> keycode. A key in the main typing block wins, then the
    simplest modifiers, then the lowest keycode."""
    lib = _xkb()
    rule_names = _RuleNames(*(n.encode() for n in names))
    keymap = lib.xkb_keymap_new_from_names(lib.xkb_context_new(0), ctypes.byref(rule_names), 0)
    if not keymap:
        raise OSError(f"libxkbcommon can't build a keymap from {names}")
    chars: dict[str, tuple[str, int]] = {}
    syms: dict[int, int] = {}
    # X11 keycodes stop at 255, so XWayland never sees the keys above that. The
    # US keymap has "#" and "$" on such keys, and they were silently lost.
    last = min(lib.xkb_keymap_max_keycode(keymap), _X11_LAST_KEYCODE)
    keycodes = range(lib.xkb_keymap_min_keycode(keymap), last + 1)
    candidates: list[tuple[bool, int, int, int]] = []  # (outside main block, level, keycode, keysym)
    for level, (_, mask) in enumerate(_LEVELS):
        state = lib.xkb_state_new(keymap)
        lib.xkb_state_update_mask(state, mask, 0, 0, 0, 0, 0)
        for code in keycodes:
            sym = lib.xkb_state_key_get_one_sym(state, code)
            if sym:
                candidates.append((code > _MAIN_BLOCK_LAST_KEYCODE, level, code, sym))
        lib.xkb_state_unref(state)
    for _, level, code, sym in sorted(candidates):
        mods = _LEVELS[level][0]
        if not mods:
            syms.setdefault(sym, code)
        point = lib.xkb_keysym_to_utf32(sym)
        if point:
            chars.setdefault(chr(point), (mods, code))
    return chars, syms


def _run(cmd: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, check=False, capture_output=True, text=True, timeout=10)


def _keyboard_names() -> tuple[str, str, str, str, str] | None:
    """The main keyboard's keymap names. None if sendshortcut can't be
    trusted: it reads keys on the first layout only, and while some program's
    virtual keyboard is the main one, keys arrive wrong or not at all, though
    Hyprland still answers "ok"."""
    result = _run(["hyprctl", "devices", "-j"])
    if result.returncode != 0:
        return None
    keyboards = json.loads(result.stdout).get("keyboards", [])
    keyboard = next((k for k in keyboards if k.get("main")), None)
    if keyboard is None or keyboard.get("active_layout_index", 0) != 0:
        return None
    if keyboard.get("name", "").startswith("hl-virtual-keyboard"):
        return None
    rules, model, layout, variant, options = (
        keyboard.get(n, "") for n in ("rules", "model", "layout", "variant", "options")
    )
    return rules, model, layout, variant, options


def _send(chords: list[tuple[str, int]]) -> bool:
    """Send each (mods, keycode) to the focused window, in order. False if
    Hyprland refused the very first key; raises if it stopped part way, since
    falling back then would type the start of the text twice."""
    window = json.loads(_run(["hyprctl", "activewindow", "-j"]).stdout).get("address", "")
    if not window.startswith("0x"):
        return False
    lua = _run(["hyprctl", "dispatch", "hl.dsp.no_op()"]).stdout.strip() == "ok"

    def command(mods: str, code: int) -> str:
        if lua:
            return f'dispatch hl.dsp.send_shortcut({{ mods = "{mods}", key = "code:{code}", window = "address:{window}" }})'
        return f"dispatch sendshortcut {mods}, code:{code}, address:{window}"

    sent = 0
    for start in range(0, len(chords), _BATCH):
        batch = chords[start : start + _BATCH]
        result = _run(["hyprctl", "--batch", " ; ".join(command(*chord) for chord in batch)])
        done = sum(line == "ok" for line in result.stdout.split("\n"))
        sent += done
        if done != len(batch):
            if sent == 0:
                return False
            raise RuntimeError(f"Hyprland stopped after {sent} of {len(chords)} keys: {result.stdout.strip()[-200:]}")
    return True


def type_text(text: str) -> bool:
    try:
        names = _keyboard_names()
        if names is None:
            return False
        chars = _tables(names)[0]
        text = text.replace("\r\n", "\n").replace("\n", "\r")
        chords = [chars[c] for c in text if c in chars]
        if len(chords) != len(text):
            return False  # something this layout has no key for
        return _send(chords)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return False


def press_combo(mods: list[str], target: str) -> bool:
    try:
        names = _keyboard_names()
        if names is None or any(m.lower() not in _MODS for m in mods):
            return False
        chars, syms = _tables(names)
        name = _KEY_NAMES.get(target.lower())
        if name is None and len(target) == 1 and target.lower() in chars:
            extra, code = chars[target.lower()]
        else:
            sym = _xkb().xkb_keysym_from_name((name or target).encode(), 0)
            if sym not in syms:
                return False
            extra, code = "", syms[sym]
        wanted = dict.fromkeys([*(_MODS[m.lower()] for m in mods), *extra.split()])
        return _send([(" ".join(wanted), code)])
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return False
