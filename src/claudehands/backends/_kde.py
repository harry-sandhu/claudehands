"""KDE/KWin backend for linux.py's compositor-coupled window/workspace/cursor
calls -- used instead of the hyprctl-based (or swaymsg-based) implementations
in linux.py whenever KWin, not Hyprland or Sway, is the active compositor
(see linux.py's _KDE_ACTIVE).

Unlike Hyprland and Sway, KWin has no CLI IPC tool (no `hyprctl`/`swaymsg`
equivalent). Window management here goes through KWin's own *scripting* API:
a small JavaScript snippet is loaded into KWin's own process via its
`org.kde.kwin.Scripting` D-Bus interface (confirmed live against KWin 6.8.4),
runs inside KWin with access to the `workspace` global object and each
window's live properties, and reports its result back by printing a line
with a unique marker -- see _run_script() below for exactly how that result
gets back out, and why.

Everything below normalizes to the exact JSON key vocabulary Hyprland's own
`hyprctl clients -j`/`activewindow -j` use (address, at, size, workspace,
floating, fullscreen, pid, class, title, xwayland), the same vocabulary
_sway.py also normalizes to, so linux.py's shared helpers and server.py's
find_window()/wait_for_window() need no changes to work against any of the
three compositors.

Confirmed live against a nested `kwin_wayland` 6.8.4 session (not assumed
from docs): window listing/geometry/focus/move/resize/minimize/maximize/
restore/close, moving a window between virtual desktops, and the exact C++
class name (via a window object's own toString(), e.g.
"KWin::X11Window(0x...)" vs "KWin::XdgToplevelWindow(0x...)") that reliably
distinguishes an XWayland window from a native one -- KWin's scripting API
does not expose this as a plain boolean property the way Sway's "shell"
tree field does, so toString() is the only way found to get it.

Three real, confirmed gaps, found by testing, not assumed from "KWin isn't
wlroots-based so it might not have wlroots' extensions":

- **KWin does not implement zwlr_virtual_pointer_v1 or
  zwp_virtual_keyboard_v1 at all** -- confirmed live by running this
  project's own _wayland_input.py/_wayland_keyboard.py against a real
  nested KWin session: both immediately raise ProtocolUnavailable. Those
  are wlroots-specific protocol extensions; KWin, not being wlroots-based,
  simply never advertises them. This means mouse click/drag/scroll and
  keyboard typing are **not** root-free on KDE at all -- every one of
  those calls falls through to the existing ydotool fallback already in
  linux.py, automatically and with no code changes needed here (the
  existing `except ProtocolUnavailable: pass` branches already do exactly
  the right thing once the protocol probe fails). KWin does separately
  expose `/org/kde/KWin/EIS/RemoteDesktop`, the portal-standard
  libei-based remote-input mechanism -- a real, different, root-free path
  that was not implemented here (a new wire protocol, out of scope for
  this pass); noting it as the actual way forward if KDE's root
  requirement needs solving later, rather than pretending wlroots'
  extensions might show up with a newer KWin version.
- **`workspace.cursorPos` is read-only** -- confirmed live, assigning to
  it raises a script error ("Cannot assign to read-only property
  cursorPos"). So, like Sway, there is no way to set the cursor's
  absolute position via KWin's own API. *Unlike* Sway, though,
  `workspace.cursorPos` CAN be *read* -- confirmed live. This means
  get_mouse_position() works on KDE (unlike Sway, where it's unsupported
  outright), and move_mouse() can use the same self-calibrating-ydotool
  technique linux.py's own _calibrate_ydotool_scale() uses for Hyprland,
  reading back through this module's cursor_pos() instead of
  `hyprctl cursorpos`. The full round-trip (send a ydotool absolute move,
  read cursorPos back, see it match) could not be meaningfully exercised
  in the nested-KWin-inside-Hyprland sandbox this was developed in: ydotool
  injects at the real kernel evdev level, which moved the *host* Hyprland
  session's cursor, not the nested KWin's internal one, since the nested
  window didn't have real pointer focus on the host desktop at the time.
  On a real (non-nested) KDE Plasma session, KWin IS the one compositor
  directly receiving ydotool's injected events, so this limitation is a
  property of the test sandbox, not of the technique -- but the full
  calibrated round-trip is accordingly unverified, not confirmed, unlike
  everything else in this module. See STATUS.md.
- **`grim` cannot capture KWin at all** -- confirmed live, it exits with
  "compositor doesn't support the screen capture protocol", because KWin
  implements neither of the capture protocols grim speaks. KWin's own
  capture interface (org.kde.KWin.ScreenShot2 on D-Bus) only answers
  programs KDE has approved on Plasma 6.0 to 6.7, and getting a Python
  interpreter approved would hand every Python script on the machine the
  same right. So screenshot() below runs Spectacle, KDE's own screenshot
  tool, which KDE approves itself (read in its source for Plasma 6.0 to
  6.7; run here on 6.8.4 only).
"""

import json
import math
import os
import re
import shutil
import struct
import subprocess
import tempfile
import time
import uuid
import zlib
from pathlib import Path

_QDBUS = shutil.which("qdbus6") or shutil.which("qdbus-qt6") or shutil.which("qdbus")
# qdbus6 (Qt6) is checked first since Plasma 6 is Qt6-only, but D-Bus itself
# doesn't care which Qt version built the client talking over it -- the
# plain Qt5 `qdbus` binary (confirmed present and working on this project's
# own dev/test machine, which has Qt5 tools installed only as an unrelated
# general dev dependency) talks to KWin 6.8.4 over D-Bus exactly as well as
# qdbus6 would. Whichever is actually installed is fine; this just prefers
# the version-matched one when both happen to be present.


def _run(
    cmd: list[str], timeout: int | None = 10, env: dict[str, str] | None = None
) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, check=False, capture_output=True, text=True, timeout=timeout, env=env)


def _require_ok(result: subprocess.CompletedProcess, action: str) -> None:
    if result.returncode != 0:
        raise RuntimeError(f"{action} failed: {result.stderr.strip() or result.stdout.strip()}")


def _qdbus_bin() -> str:
    if _QDBUS is None:
        raise RuntimeError(
            "no qdbus binary found (tried qdbus6, qdbus-qt6, qdbus) -- KDE "
            "support needs one of these to talk to KWin's scripting D-Bus "
            "interface. Install qt6-tools or qt5-tools (either works, see "
            "this module's docstring for why)."
        )
    return _QDBUS


def _kwin_pid() -> int:
    """The real kwin_wayland process's PID, via a generic D-Bus call
    (GetConnectionUnixProcessID) rather than pgrep -- there can only be one
    real owner of the well-known "org.kde.KWin" bus name at a time, so this
    is unambiguous in a way pattern-matching process names isn't (e.g. a
    stray earlier test instance still running). Needed to filter
    journalctl to exactly this process's own log lines in _run_script()."""
    result = _run([
        _qdbus_bin(), "org.freedesktop.DBus", "/org/freedesktop/DBus",
        "org.freedesktop.DBus.GetConnectionUnixProcessID", "org.kde.KWin",
    ])
    _require_ok(result, "look up KWin's D-Bus connection (is KWin actually running?)")
    return int(result.stdout.strip())


def _run_script(js_body: str, timeout: float = 5.0) -> str:
    """Run `js_body` inside KWin's own process via its scripting API, and
    return whatever it passed to the emit() helper this wraps it with.

    How this actually gets a result back out, confirmed live: a KWin script
    can't just "return a value" to its caller -- it runs asynchronously
    inside KWin's own event loop once started, with no synchronous
    call/response channel back to whoever loaded it. What *does* work,
    confirmed live: KWin's scripting print() function routes through the
    Qt "js" logging category, and -- also confirmed live, with no
    QT_LOGGING_RULES override of any kind in effect -- that category is
    NOT filtered out by any default severity rule, so print() output
    reaches wherever KWin's own stdout/stderr already goes. On a real
    desktop session (started under systemd, no attached TTY), this is the
    user's own systemd journal, confirmed live by reading it back via
    `journalctl --user _PID=<kwin's own pid>` with zero environment
    changes to the already-running KWin process -- so this technique needs
    no cooperation from how the user's KDE session happens to be started,
    only that systemd/journald is the logging backend in use.

    `js_body` is wrapped in a try/catch (a JS exception inside the script
    would otherwise just vanish with nothing printed, leaving this
    function to time out with no clue why) and given one helper,
    `emit(x)`, that print()s `x` prefixed with a single-use random marker
    -- generated fresh per call specifically so a *stale* result line left
    over from an earlier, unrelated call can never be mistaken for this
    call's own result, which a fixed/shared marker string would risk under
    any kind of call overlap.

    The loaded script is unloaded again before returning (confirmed live:
    this actually deregisters it -- isScriptLoaded() returns false
    afterward -- and confirmed to leave zero persistent trace, a kwinrc
    byte-for-byte diff before/after a load+unload cycle was identical), so
    repeated calls over a long-running MCP server session don't accumulate
    loaded scripts inside KWin.

    Requires journald as the logging backend (the default on every
    systemd-based distro, which is what KDE Plasma overwhelmingly ships
    on) -- a non-systemd KDE session has no journal for this to read, and
    this raises a clear RuntimeError there rather than hanging silently.
    """
    qdbus = _qdbus_bin()
    nonce = uuid.uuid4().hex
    marker = f"CLAUDEHANDS:{nonce}:"
    # js_body runs inside an IIFE, not bare at top level -- confirmed live
    # that a bare top-level `return` (used by _window_js()/_find_desktop_js()
    # below to stop a script early after a not-found error) is itself a
    # syntax error outside a function, which -- like any parse-time error
    # here -- silently swallows the *entire* script with no output at all,
    # not just that statement. Wrapping in a real function makes `return`
    # valid.
    wrapped = (
        "function emit(x) { print(" + repr(marker) + " + x); }\n"
        "try {\n(function() {\n" + js_body + "\n})();\n} catch (e) { emit(\"ERROR:\" + e); }"
    )
    fd, path_str = tempfile.mkstemp(suffix=".js", prefix="claudehands-kde-")
    path = Path(path_str)
    try:
        with os.fdopen(fd, "w") as f:
            f.write(wrapped)
        plugin_name = "claudehands" + nonce
        pid = _kwin_pid()
        _require_ok(
            _run([qdbus, "org.kde.KWin", "/Scripting", "org.kde.kwin.Scripting.loadScript", str(path), plugin_name]),
            "KWin Scripting.loadScript",
        )
        _require_ok(
            _run([qdbus, "org.kde.KWin", "/Scripting", "org.kde.kwin.Scripting.start"]),
            "KWin Scripting.start",
        )
        deadline = time.monotonic() + timeout
        line = None
        while time.monotonic() < deadline:
            result = _run(["journalctl", "--user", f"_PID={pid}", "-n", "200", "--no-pager", "-o", "cat"])
            if result.returncode != 0:
                raise RuntimeError(
                    f"journalctl failed ({result.stderr.strip()}) -- KDE support needs a "
                    "systemd journal to read KWin script results back from; a "
                    "non-systemd KDE session is not supported."
                )
            for candidate in reversed(result.stdout.splitlines()):
                if marker in candidate:
                    line = candidate
                    break
            if line is not None:
                break
            time.sleep(0.05)
        _run([qdbus, "org.kde.KWin", "/Scripting", "org.kde.kwin.Scripting.unloadScript", plugin_name])
        if line is None:
            raise RuntimeError(
                f"KWin script produced no result within {timeout}s -- see "
                "_run_script()'s docstring for how this is supposed to work."
            )
        payload = line.split(marker, 1)[1]
        if payload.startswith("ERROR:"):
            raise RuntimeError(f"KWin script error: {payload[len('ERROR:'):]}")
        return payload
    finally:
        path.unlink(missing_ok=True)


# "x,y WIDTHxHEIGHT", the format slurp prints and grim takes. Each number is
# left to float() to read: KWin reports fractional window geometry on scaled
# screens, and Python writes a very small float as e.g. 1e-14.
_GEOMETRY = re.compile(r"(\S+),(\S+) (\S+)x(\S+)")


def screenshot(geometry: str | None = None) -> bytes:
    """Capture all screens as one PNG, or only `geometry` if given, using
    Spectacle (see this module's docstring for why not grim).

    Two things about how Spectacle is run:

    - It gets a throwaway config directory. With the user's own one,
      confirmed live, every capture would overwrite Spectacle's "last saved
      to" setting, and would also replace the clipboard for anyone who has
      Spectacle set to copy the file location after saving.
    - A failed capture in its background mode only logs a warning and still
      exits 0 (from its source), so success is judged by whether it actually
      saved a picture. Qt would send that warning to the journal when there
      is no terminal, hence QT_FORCE_STDERR_LOGGING, to be able to report it.

    Cropping starts from a PPM rather than a PNG because PPM is raw pixels:
    decoding a full-screen PNG in pure Python takes seconds, and an imaging
    library would be a heavy dependency for this one job."""
    spectacle = shutil.which("spectacle")
    if spectacle is None:
        raise RuntimeError(
            "screenshots on KDE need Spectacle, KDE's own screenshot tool, which "
            "isn't installed. The package is `spectacle` on Arch and Fedora, "
            "`kde-spectacle` on Debian and Ubuntu."
        )
    with tempfile.TemporaryDirectory(prefix="claudehands-kde-") as tmp:
        path = Path(tmp) / ("screen.png" if geometry is None else "screen.ppm")
        result = _run(
            [spectacle, "--new-instance", "--background", "--nonotify", "--fullscreen", "--output", str(path)],
            timeout=30,
            env={**os.environ, "XDG_CONFIG_HOME": tmp, "QT_FORCE_STDERR_LOGGING": "1"},
        )
        picture = path.read_bytes() if result.returncode == 0 and path.exists() else b""
    if not picture:
        reason = "\n".join(result.stderr.strip().splitlines()[-5:]) or "it gave no reason"
        raise RuntimeError(f"Spectacle saved no picture (exit code {result.returncode}): {reason}")
    if geometry is None:
        return picture
    desktop = json.loads(_run_script(
        "var g = workspace.virtualScreenGeometry; emit(JSON.stringify([g.x, g.y, g.width, g.height]));"
    ))
    return _crop_to_png(picture, geometry, desktop)


def _crop_to_png(ppm: bytes, geometry: str, desktop: list[float]) -> bytes:
    """Cut `geometry` out of a PPM picture of the whole desktop.

    `geometry` and `desktop` (x, y, width, height) are in KWin's logical
    coordinates, while the picture is in physical pixels, so with display
    scaling the two differ. Confirmed live that the ratio is the same across
    the whole picture, even with screens at different scales (Spectacle
    enlarges everything to the highest one), so it can be read off the
    picture's own size.

    Halves are rounded up, as KWin does when it places a window. Python's
    own round() goes to the nearest even number instead, and confirmed live
    at 150% scaling, that cuts off a row of the window."""
    header = re.match(rb"P6\s+(\d+)\s+(\d+)\s+255\s", ppm)
    area = _GEOMETRY.fullmatch(geometry)
    if header is None or area is None:
        raise RuntimeError(f"can't crop to {geometry!r}: unexpected picture format or area")
    columns, rows = int(header[1]), int(header[2])
    pixels = memoryview(ppm)[header.end():]
    x, y, width, height = map(float, area.groups())
    left, top, desktop_width, desktop_height = desktop
    scale_x, scale_y = columns / desktop_width, rows / desktop_height
    x1, x2 = (min(max(math.floor((v - left) * scale_x + 0.5), 0), columns) for v in (x, x + width))
    y1, y2 = (min(max(math.floor((v - top) * scale_y + 0.5), 0), rows) for v in (y, y + height))
    if x1 == x2 or y1 == y2:
        raise RuntimeError(f"nothing to capture: {geometry!r} is entirely off screen")
    # A PNG row is one filter byte (0: none) followed by its raw pixels.
    lines = b"".join(b"\0" + pixels[(row * columns + x1) * 3:(row * columns + x2) * 3] for row in range(y1, y2))

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", x2 - x1, y2 - y1, 8, 2, 0, 0, 0))  # 8-bit RGB
        + chunk(b"IDAT", zlib.compress(lines))
        + chunk(b"IEND", b"")
    )


_FIND_WINDOW_JS = """
var clients = workspace.windowList();
var target = null;
for (var i = 0; i < clients.length; i++) {
    if (String(clients[i].internalId) === %(address)s) { target = clients[i]; break; }
}
if (target === null) { emit("ERROR:no window with that address"); return; }
"""


def _window_js(address: str) -> str:
    """JS snippet (not a full script) that leaves the matching window in
    the local variable `target`, or emits an error and stops if none
    matches -- used as a prefix by every by-address operation below.

    `internalId` is not a plain JS string -- confirmed live, `typeof
    clients[i].internalId` reports "object" (it's a wrapped QUuid), and a
    bare `===` against a Python-side string that formats identically
    (e.g. "{c020dd50-...}") always returns false despite looking equal --
    only `String(...)` coercion on both sides matches. JSON.stringify()
    elsewhere in this module (see _normalize_js()) already produces the
    right text without this wrapping, so this quirk is specific to `===`
    comparison, not serialization.

    The error message deliberately doesn't echo `address` back (an earlier
    version did, via plain string interpolation into the JS source rather
    than a JS string literal -- confirmed live this breaks on any address
    containing a quote or brace, which internalId's own "{uuid}" format
    always does, producing a syntax error that silently swallows the
    *entire* script, not just that line, since try/catch can't catch a
    parse-time error). The trailing `return` (confirmed live to be valid
    at top level in a KWin script, unlike a plain `<script>` tag's global
    scope in a browser) stops execution here instead of falling through
    into code that assumes `target` is non-null -- an earlier version
    without it let a TypeError from the fall-through code overwrite this
    clearer error with a confusing one, since this function's caller only
    ever sees the *last* thing a script emitted."""
    return _FIND_WINDOW_JS % {"address": json.dumps(address)}


def _normalize_js(var: str = "target") -> str:
    """JS expression producing the shared Hyprland-vocabulary JSON object
    for the window held in `var`. `pos`/`size` reuse `frameGeometry`,
    confirmed live to already be absolute screen coordinates (no separate
    decoration-offset split the way Sway's rect/deco_rect needed)."""
    return (
        "{"
        f"address: {var}.internalId,"
        f"at: [{var}.frameGeometry.x, {var}.frameGeometry.y],"
        f"size: [{var}.frameGeometry.width, {var}.frameGeometry.height],"
        f"class: {var}.resourceClass,"
        f"title: {var}.caption,"
        f"pid: {var}.pid,"
        "workspace: {id: null, name: '', type: 'regular'},"
        "floating: true,"
        f"fullscreen: {var}.fullScreen ? 1 : 0,"
        f"xwayland: {var}.toString().indexOf('X11Window') !== -1"
        "}"
    )


def client_info(address: str) -> dict:
    result = _run_script(_window_js(address) + f"emit(JSON.stringify({_normalize_js()}));")
    return json.loads(result)


def list_windows() -> str:
    result = _run_script(
        "var clients = workspace.windowList();"
        "var out = [];"
        "for (var i = 0; i < clients.length; i++) {"
        f"  var target = clients[i]; out.push({_normalize_js()});"
        "}"
        "emit(JSON.stringify(out));"
    )
    return result


def active_window() -> str:
    result = _run_script(
        "var target = workspace.activeWindow;"
        "if (target === null) { emit('ERROR:no active window'); }"
        f"else {{ emit(JSON.stringify({_normalize_js()})); }}"
    )
    return result


def focus_window(address: str) -> str:
    _run_script(_window_js(address) + "workspace.activeWindow = target; emit('ok');")
    return "ok"


def _find_desktop_js(workspace_name: str) -> str:
    """JS snippet leaving the matching VirtualDesktop object in `desktop`,
    matched by x11DesktopNumber if `workspace_name` is a plain digit string
    (mirrors Hyprland/Sway accepting a bare workspace number) or by name
    otherwise -- confirmed live that workspace.currentDesktop/a window's
    `desktops` property must be assigned the actual live object, not a
    re-derived string built from its `id`, which raises
    "Cannot assign QString to KWin::VirtualDesktop*" (confirmed live)."""
    matcher = (
        f"d.x11DesktopNumber === {int(workspace_name)}"
        if workspace_name.isdigit()
        else f"d.name === {json.dumps(workspace_name)}"
    )
    return (
        "var desktop = null;"
        "var __desktops = workspace.desktops;"
        "for (var __i = 0; __i < __desktops.length; __i++) {"
        f"  var d = __desktops[__i]; if ({matcher}) {{ desktop = d; break; }}"
        "}"
        "if (desktop === null) { emit('ERROR:no matching workspace'); }"
    )


def switch_workspace(workspace: str) -> str:
    _run_script(_find_desktop_js(workspace) + "workspace.currentDesktop = desktop; emit('ok');")
    return "ok"


def set_window_workspace(address: str, workspace: str) -> str:
    """Move a window to a desktop without switching to it -- confirmed
    live that assigning a window's `desktops` property is independent of
    `workspace.currentDesktop`, so this doesn't follow the window there."""
    _run_script(
        _window_js(address) + _find_desktop_js(workspace) + "target.desktops = [desktop]; emit('ok');"
    )
    return "ok"


_NOT_MOVEABLE_NOTE = (
    "dispatched, but this window reports itself as not moveable on KDE "
    "(its own declared constraint, not a tiled/floating distinction -- "
    "KWin has no such per-window state)"
)
_NOT_RESIZEABLE_NOTE = (
    "dispatched, but this window reports itself as not resizeable on KDE "
    "(its own declared constraint, e.g. a fixed-size dialog -- confirmed "
    "live that setting frameGeometry on one silently has no effect, the "
    "same way Hyprland/Sway silently no-op on a tiled window, just for a "
    "different underlying reason)"
)


def move_window(address: str, x: int, y: int) -> str:
    result = _run_script(
        _window_js(address)
        + "if (!target.moveable) { emit('NOT_MOVEABLE'); } else {"
        f"  target.frameGeometry = {{x: {x}, y: {y}, "
        "    width: target.frameGeometry.width, height: target.frameGeometry.height};"
        "  emit('ok');"
        "}"
    )
    return _NOT_MOVEABLE_NOTE if result == "NOT_MOVEABLE" else result


def resize_window(address: str, width: int, height: int) -> str:
    result = _run_script(
        _window_js(address)
        + "if (!target.resizeable) { emit('NOT_RESIZEABLE'); } else {"
        f"  target.frameGeometry = {{x: target.frameGeometry.x, y: target.frameGeometry.y, "
        f"    width: {width}, height: {height}}};"
        "  emit('ok');"
        "}"
    )
    return _NOT_RESIZEABLE_NOTE if result == "NOT_RESIZEABLE" else result


def close_window(address: str) -> str:
    _run_script(_window_js(address) + "target.closeWindow(); emit('ok');")
    return "ok"


def list_workspaces() -> str:
    """Returns KWin's own native desktop list shape (id, x11DesktopNumber,
    name), not normalized to Hyprland's -- the same precedent _sway.py's
    own list_workspaces() already set (its swaymsg passthrough isn't
    Hyprland-shaped either), since nothing else in this project parses
    this function's own output."""
    return _run_script("emit(JSON.stringify(workspace.desktops));")


def minimize_window(address: str) -> str:
    """KWin has a native per-window `minimized` boolean -- confirmed live,
    unlike Hyprland/Sway's workspace-based workarounds, this is a first-class
    state here, not a repurposed mechanism."""
    _run_script(_window_js(address) + "target.minimized = true; emit('ok');")
    return "ok"


def restore_window(address: str) -> str:
    """Undo minimize_window() and/or maximize_window(), checking the
    window's actual current state rather than assuming which one applies --
    same reasoning as linux.py's and _sway.py's own restore_window()."""
    _run_script(
        _window_js(address)
        + "if (target.minimized) { target.minimized = false; }"
        + "if (target.maximizeMode !== 0) { target.setMaximize(false, false); }"
        + "emit('ok');"
    )
    return "ok"


def maximize_window(address: str) -> str:
    """Maximize a window via KWin's `setMaximize(vertically, horizontally)`.
    Confirmed live idempotent, like Sway's fullscreen enable/disable and
    unlike Hyprland's toggle-only dispatch: calling this twice in a row
    stays maximized (maximizeMode stays 3), it does not toggle back off --
    matches Windows' SW_MAXIMIZE semantics directly."""
    _run_script(_window_js(address) + "target.setMaximize(true, true); emit('ok');")
    return "ok"


def focused_window_is_xwayland() -> bool:
    """True if the currently focused window is an XWayland surface, or if
    that can't be determined -- same default-to-safe (True) reasoning as
    linux.py's and _sway.py's own version. Confirmed live: a window
    object's own toString() reads "KWin::X11Window(0x...)" for a real
    xterm and "KWin::XdgToplevelWindow(0x...)" for a real native-Wayland
    app -- KWin's scripting API has no plain boolean property for this,
    unlike Sway's "shell" tree field, so this is the only way found to get
    it. In practice this result almost never changes anything on KDE: the
    root-free keyboard path it would gate is unavailable here regardless
    (see this module's docstring), so every call ends at the ydotool
    fallback either way -- kept for consistency with the other two
    compositors' code shape, not because it changes behavior here."""
    try:
        result = _run_script(
            "var target = workspace.activeWindow;"
            "if (target === null) { emit('true'); }"
            "else { emit(target.toString().indexOf('X11Window') !== -1 ? 'true' : 'false'); }"
        )
        return result == "true"
    except (RuntimeError, subprocess.TimeoutExpired, ValueError):
        return True


_cursor_scale: tuple[float, float] | None = None
_cursor_scale_screen: tuple[str, int, int] | None = None


def cursor_pos() -> tuple[int, int]:
    """Read the real cursor position via `workspace.cursorPos` -- confirmed
    live readable (unlike Sway, which has no cursor query at all; see this
    module's docstring)."""
    result = _run_script("emit(JSON.stringify(workspace.cursorPos));")
    data = json.loads(result)
    return int(data["x"]), int(data["y"])


def _active_screen() -> dict:
    result = _run_script("emit(JSON.stringify(workspace.activeScreen));")
    return json.loads(result)


def _calibrate_ydotool_scale() -> tuple[float, float]:
    """Same technique and same reason as linux.py's own
    _calibrate_ydotool_scale() for Hyprland, reading the real position back
    via this module's cursor_pos() (workspace.cursorPos) instead of
    `hyprctl cursorpos` -- see this module's docstring for why the full
    round-trip is confirmed-possible in principle (cursorPos is readable)
    but not confirmed end-to-end in the sandbox this was developed in."""
    global _cursor_scale, _cursor_scale_screen
    screen = _active_screen()
    geometry = screen["geometry"]
    screen_key = (screen.get("name", ""), geometry["width"], geometry["height"])
    if _cursor_scale is not None and _cursor_scale_screen == screen_key:
        return _cursor_scale
    ref_x, ref_y = geometry["width"] // 4, geometry["height"] // 4
    _require_ok(
        _run(["ydotool", "mousemove", "-a", str(ref_x), str(ref_y)]),
        "ydotool mousemove (calibration)",
    )
    actual_x, actual_y = cursor_pos()
    scale_x = actual_x / ref_x if ref_x else 1.0
    scale_y = actual_y / ref_y if ref_y else 1.0
    _cursor_scale = (scale_x, scale_y)
    _cursor_scale_screen = screen_key
    return _cursor_scale


def move_mouse(x: int, y: int) -> None:
    """Move the cursor via a self-calibrated ydotool absolute move -- see
    this module's docstring and _calibrate_ydotool_scale() for why this is
    possible on KDE (cursorPos is readable) unlike on Sway (where it isn't,
    and move_mouse() there is uncalibrated best-effort instead)."""
    scale_x, scale_y = _calibrate_ydotool_scale()
    corrected_x = round(x / scale_x) if scale_x else x
    corrected_y = round(y / scale_y) if scale_y else y
    _require_ok(
        _run(["ydotool", "mousemove", "-a", str(corrected_x), str(corrected_y)]),
        "ydotool mousemove (kde)",
    )
