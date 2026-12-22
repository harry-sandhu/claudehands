"""Linux/Wayland (Hyprland) backend: grim/slurp, ydotool, wtype, hyprctl.

Scroll prefers wlrctl (real wlr-virtual-pointer axis events) when it's
installed, and falls back to Page-Up/Page-Down keypresses via wtype when
it isn't -- see scroll() below.
"""

import shutil
import subprocess
import tempfile
from pathlib import Path

SUPPORTS_SCROLL = True
SUPPORTS_REGION_SCREENSHOT = True

_CLICK_CODES = {"left": "0xC0", "right": "0xC1", "middle": "0xC2"}
_HAS_WLRCTL = shutil.which("wlrctl") is not None


def _run(cmd: list[str], timeout: int = 10) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)


def _require_ok(result: subprocess.CompletedProcess, action: str) -> None:
    if result.returncode != 0:
        raise RuntimeError(f"{action} failed: {result.stderr.strip() or result.stdout.strip()}")


def screenshot(region: bool = False) -> bytes:
    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as f:
        path = Path(f.name)
    try:
        cmd = ["grim"]
        if region:
            slurp_result = _run(["slurp"])
            _require_ok(slurp_result, "slurp region selection")
            cmd += ["-g", slurp_result.stdout.strip()]
        cmd.append(str(path))
        _require_ok(_run(cmd), "grim screenshot")
        return path.read_bytes()
    finally:
        path.unlink(missing_ok=True)


def list_windows() -> str:
    result = _run(["hyprctl", "clients", "-j"])
    _require_ok(result, "hyprctl clients")
    return result.stdout


def active_window() -> str:
    result = _run(["hyprctl", "activewindow", "-j"])
    _require_ok(result, "hyprctl activewindow")
    return result.stdout


def focus_window(address: str) -> str:
    result = _run(["hyprctl", "dispatch", "focuswindow", f"address:{address}"])
    _require_ok(result, "hyprctl focuswindow")
    return result.stdout.strip() or "ok"


def move_mouse(x: int, y: int) -> None:
    _require_ok(_run(["ydotool", "mousemove", "-a", str(x), str(y)]), "ydotool mousemove")


def click(button: str = "left", double: bool = False) -> None:
    if button not in _CLICK_CODES:
        raise ValueError(f"button must be one of {list(_CLICK_CODES)}")
    clicks = 2 if double else 1
    for _ in range(clicks):
        _require_ok(_run(["ydotool", "click", _CLICK_CODES[button]]), "ydotool click")


def type_text(text: str) -> None:
    _require_ok(_run(["wtype", text]), "wtype")


def press_combo(mods: list[str], target: str) -> None:
    """mods/target use wtype/xkbcommon names: shift, ctrl, alt, logo, capslock, altgr."""
    args = ["wtype"]
    for m in mods:
        args += ["-M", m]
    args += ["-k", target]
    for m in reversed(mods):
        args += ["-m", m]
    _require_ok(_run(args), "wtype key combo")


def scroll(amount: int) -> None:
    """Positive scrolls up, negative scrolls down.

    Prefers wlrctl (sends a real axis event over wlr-virtual-pointer; not in
    official Arch repos, but on the AUR: `yay -S wlrctl`). The scroll-unit-
    to-"one wheel notch" scaling below (15 units/step) and the up/down sign
    convention are both best-effort and not independently verified against a
    real app -- if it scrolls the wrong way or too far/little, adjust here.

    Without wlrctl, falls back to Page-Up/Page-Down keypresses, which pages
    focused text/list/web content but isn't a real wheel event -- it won't
    do anything in an app that only reacts to scroll (e.g. some canvases),
    and it moves a full page per unit of `amount`, not a wheel notch.
    """
    if amount == 0:
        return
    if _HAS_WLRCTL:
        dy = -amount * 15
        _require_ok(_run(["wlrctl", "pointer", "scroll", str(dy), "0"]), "wlrctl pointer scroll")
        return
    key_name = "Prior" if amount > 0 else "Next"  # xkb names for Page_Up/Page_Down
    for _ in range(abs(amount)):
        _require_ok(_run(["wtype", "-k", key_name]), "wtype page-scroll fallback")
