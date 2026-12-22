"""Linux/Wayland (Hyprland) backend: grim/slurp, ydotool, wtype, hyprctl."""

import subprocess
import tempfile
from pathlib import Path

SUPPORTS_SCROLL = False
SUPPORTS_REGION_SCREENSHOT = True

_CLICK_CODES = {"left": "0xC0", "right": "0xC1", "middle": "0xC2"}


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
    raise NotImplementedError("ydotool has no scroll/wheel command")
