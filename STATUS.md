# Status

Plain summary of what's actually proven to work, what's written but
unproven, and what's not built at all. Updated as of `v0.5.0` plus the
unreleased KDE screenshot fix (2026-12-25). See `CHANGELOG.md` for the
detailed history and `README.md`'s "Known limitations" for per-feature
caveats.

## Works, verified against a real desktop

All of this has been run against a real Hyprland session on real
windows, not just written to spec:

- Screenshots (full screen, one window, interactive region select)
- Mouse: move, click (single/double/triple), drag, scroll (vertical +
  horizontal). Click/drag/scroll now prefer a root-free path
  (`_wayland_input.py`, a direct `zwlr_virtual_pointer_v1` client) over
  ydotool, with an automatic ydotool fallback if a compositor doesn't
  support it -- see the note below this list; this specific path is new
  and has less real-world mileage than the rest of this section.
- Keyboard: type text, key combos, hold/release (`key_down`/`key_up`),
  paste via clipboard. Against native Wayland windows, these now prefer
  a root-free path (`_wayland_keyboard.py`, a direct
  `zwp_virtual_keyboard_v1` client) over ydotool, falling back to
  ydotool automatically if the compositor doesn't support it; against
  XWayland windows they always use ydotool -- see the note below this
  list for why.
- Window management: list, focus, close, move, resize, minimize,
  maximize, restore, tiled/floating toggle, workspace switching
- Clipboard read/write
- `find_elements()`: querying an app's accessibility tree (AT-SPI) and
  clicking an element found that way, by role/name, instead of
  guessing coordinates from a screenshot

Verification means launching a real app, calling the tool, and
checking the actual on-screen result (a screenshot, a window's real
state via `hyprctl`, a dialog actually closing when its button is
clicked), not just "the function returned without raising."

The root-free virtual-pointer path above (`_wayland_input.py`) was
verified the same way, in the same session it was written: a real
`zenity` dialog's button closed when clicked through it, dragging
across a real text field and reading the clipboard back confirmed the
expected text was actually selected, and scrolling a real multi-line
text view changed what was on screen. That's real verification, not a
guess -- but it's one implementing session's testing against one app on
one machine, not the years of incidental real-world use the ydotool
path above has had. Treat it as verified-but-young, not
equally-battle-tested, until it's been exercised across more apps and
compositor versions.

The root-free keyboard path (`_wayland_keyboard.py`) was verified the
same way: typing a real string (letters, digits, punctuation, a Euro
sign and an emoji) into a real `zenity` entry field, reading the
dialog's on-screen contents back via a screenshot, and separately
confirming `press_combo`'s named-key path by selecting-all and
backspacing through a real field. It does *not* work against XWayland
windows, and this isn't a guess either: typing into a real `xterm` was
confirmed to come out as garbage (XWayland decoding against its own
default keymap instead of the one this module uploads), so XWayland
windows are routed to ydotool automatically via
`_focused_window_is_xwayland()`. Like the pointer path, this is one
implementing session's testing on one machine -- verified-but-young for
native Wayland, confirmed-unworkable (by design, routed around) for
XWayland.

## Root is no longer always required

Until `v0.2.0`, every mouse/keyboard action went through `ydotool`,
which needs root once (to set up `/dev/uinput` access) regardless of
what you were actually doing. That's no longer true:

- **Mouse** (move, click, drag, scroll): root-free unconditionally, via
  `_wayland_input.py`. `ydotool` is only used as a fallback if a
  compositor doesn't support the Wayland protocol this needs.
- **Keyboard against a native Wayland window**: root-free, via
  `_wayland_keyboard.py`.
- **Keyboard against an XWayland window**: still needs `ydotool` (so
  still needs root once), because XWayland doesn't pick up a keymap
  uploaded via the root-free protocol -- confirmed live, not assumed;
  see the note above this section.

So: on a desktop that's gone fully native-Wayland (increasingly the
default), nothing claudehands does needs root at all anymore. The
remaining root requirement is specifically "I need to type into an
XWayland app," not a blanket requirement for all input.

This was checked against hypruse directly, not assumed: installed
hypruse 0.17.0 from PyPI and called its own `input.type_text()` live
against a real XWayland `xterm` and a real native-Wayland `zenity
--entry`, on the default (non-named) seat its default/common path uses.
Reading its source first explains why: on a default seat,
`type_text()`/`key_combo()` shell out to the real `wtype` binary, the
same binary and protocol already found broken against XWayland here;
hypruse's own `VirtualKeyboard` class (used only on a named/second
seat, for a different reason -- `wtype` can't target a seat) builds its
keymap with the identical "one keycode per character" technique tried
here, and a comment in hypruse's own `wire.py` already says why that
doesn't help XWayland: "XWayland apps read the codes on the seat's
layout," not whatever keymap the virtual keyboard just uploaded. The
live test confirmed it: the same `type_text("Hello123")` call produced
the correct text in `zenity`'s native-Wayland entry field, and
`^[1223456` -- the same kind of garbled PC101-row keycode output
documented above -- in the focused XWayland `xterm`. So this isn't a
competitive gap; it's a limitation of the `zwp_virtual_keyboard_v1`
protocol against XWayland that at least one other project hits too,
and claudehands is at least as honest about it.

## Sway support

Added and live-tested against a real nested `sway` session (not just read
from `man sway`/`man sway-ipc`, though those were read first and then
checked against real behavior, which caught two real surprises -- see
below). Confirmed working, the same way as the Hyprland rigor above
(a real app, a real on-screen result checked, not just "no exception"):

- Window management: list, focus, close, move/resize (floating only,
  same as Hyprland), minimize/restore (via Sway's own native scratchpad,
  not a copy of Hyprland's special-workspace hack), maximize/restore
  (Sway's `fullscreen enable`/`disable` are each idempotent, unlike
  Hyprland's toggle-only dispatch -- confirmed live, calling enable twice
  stays fullscreen), workspace switching, moving a window to a workspace
  without following.
- The root-free mouse click/drag/scroll path (`_wayland_input.py`) and
  the root-free keyboard path (`_wayland_keyboard.py`, native-Wayland
  windows only, same XWayland caveat as Hyprland above): both reused
  completely unchanged, since Sway is wlroots-based and speaks the same
  protocols. Confirmed live: a root-free click landed on a real `zenity`
  dialog's "Yes" button and closed it; `type_text()`/`press_combo()`
  typed a real string into a real `zenity` entry field and submitted it
  correctly, routed entirely through `linux.py`'s own public functions,
  not called directly.
- `screenshot(window=...)`: confirmed live, correctly cropped to a real
  window's actual on-screen bounds using Sway's own geometry.

Two real surprises found only by testing, not by reading docs:

- **Sway's `move absolute position` errors outright on a tiled window**
  ("Only floating containers can be moved to an absolute position"),
  unlike Hyprland's `movewindowpixel` which silently no-ops. `resize set`
  on a tiled window doesn't error, but silently reinterprets the numbers
  as percentage points instead of pixels (the documented behavior for
  tiled containers) -- neither is what a caller expects from
  `move_window()`/`resize_window()`, so both now check floating state
  *before* sending the command and return the same
  "tiled, call toggle_floating() first" response Hyprland gives, instead
  of either crashing or silently resizing by the wrong unit.
- **Sway's IPC has no way to read or set the pointer's absolute screen
  position at all** -- confirmed by reading `man 7 sway-ipc`'s complete
  message-type list (13 types, none of them cursor-related) and checking
  a real `get_seats` reply (no coordinates in it). Hyprland has
  `hyprctl cursorpos`/`movecursor` as its own extension for exactly this;
  Sway has nothing equivalent. So on Sway: `get_mouse_position()` isn't
  registered as a tool at all (`SUPPORTS_CURSOR_QUERY = False`), and
  `move_mouse()` can only send an uncalibrated `ydotool mousemove -a`
  (no way to read back where it actually landed to self-correct, unlike
  Hyprland's own calibrated fallback). This was tested live, not just
  reasoned about: a `move_mouse()` + `click()` call aimed at a real
  button, using coordinates read from a real screenshot, did *not* land
  on the button (the dialog stayed open) -- confirmed exactly the kind of
  wrong-landing failure this lack of calibration predicts. A relative
  motion from a known reference point (pinning to a screen corner first)
  does land correctly, since that's a wire-protocol-level event rather
  than ydotool's own absolute positioning, but `move_mouse()` itself
  doesn't use that technique and isn't expected to work reliably on Sway
  as a result -- treat Sway mouse *positioning* as unverified even though
  mouse *clicking/dragging/scrolling* themselves are confirmed working.

## KDE support

Added and live-tested against a real nested `kwin_wayland` 6.8.4 session.
KWin has no CLI IPC tool at all (no `hyprctl`/`swaymsg` equivalent), so
this goes through KWin's own scripting API instead: a small JavaScript
snippet is loaded into KWin's own process over its
`org.kde.kwin.Scripting` D-Bus interface and reports its result back by
printing a marker-prefixed line that gets read out of the systemd user
journal (`journalctl --user _PID=<kwin's own pid>`) -- confirmed live,
with no environment overrides of any kind, that this actually works and
leaves no persistent trace (`~/.config/kwinrc` byte-for-byte identical
before/after a load+unload cycle). See `_kde.py`'s own docstring for the
full mechanism and the three distinct KWin-scripting-engine bugs found
and fixed while building it.

Confirmed working the same way as the Hyprland/Sway rigor above (a real
app, a real on-screen result checked, not just "no exception"):

- Window management: list, focus, close, move/resize (checked against
  the window's own `moveable`/`resizeable` constraints, not a tiled/
  floating distinction -- KWin has no such per-window state at all),
  minimize/restore (via KWin's own native `minimized` boolean, a first-
  class property, not a repurposed mechanism), maximize/restore
  (`setMaximize` is idempotent, like Sway's fullscreen enable/disable and
  unlike Hyprland's toggle-only dispatch -- confirmed live, calling it
  twice stays maximized), virtual-desktop switching, moving a window to a
  desktop without following it there.
- `client_info()`/`list_windows()`/`active_window()`: confirmed live
  against a real `zenity` and a real `xterm`, including correctly
  distinguishing XWayland from native Wayland via a window object's own
  `toString()` (`"KWin::X11Window(...)"` vs `"KWin::XdgToplevelWindow(...)"`)
  -- KWin's scripting API has no plain boolean property for this, unlike
  Sway's `shell` tree field.
- `get_mouse_position()`: works on KDE. `workspace.cursorPos` is readable
  (confirmed live), unlike Sway, which has no cursor query at all.

### Screenshots on KDE

`v0.5.0` shipped with `screenshot()` broken on KDE: `grim` 1.5.0 exits 1
with "compositor doesn't support the screen capture protocol" against
KWin, and nobody had run it there. It now goes through Spectacle, KDE's
own screenshot tool, cropping its full-screen picture for one window or a
selected region. KWin's own capture interface was not used: on Plasma 6.0
to 6.7 it only answers approved programs, and approving a Python
interpreter would approve every Python script on the machine.

Checked on a headless `kwin_wayland --virtual` 6.8.4 with Spectacle 6.8.4,
through `linux.py`'s own `screenshot()`:

- full screen, and single windows at 100%, 150% and 200% scaling, on two
  screens with different scales, and hanging off the edge of the screen:
  every pixel of the result belonged to the window, and none of it was
  cut off
- region select: `slurp` ran for real and a simulated mouse drag picked
  the region, at 100% and 150%
- the clipboard and Spectacle's own settings are left as they were (run
  directly with the user's settings, Spectacle changes both)
- 30 captures in a row all succeeded
- a missing Spectacle, or a failed capture, gives an error that says why

Not checked: a real Plasma desktop session, and any Spectacle or Plasma
older than 6.8. KDE's source says Spectacle is approved to capture on
those, but that was not run. One capture early in testing returned no
picture; it could not be reproduced and the cause is unknown.

Two real gaps, found by testing, not assumed from "KWin isn't
wlroots-based":

- **KWin does not implement `zwlr_virtual_pointer_v1` or
  `zwp_virtual_keyboard_v1` at all** -- confirmed live by running this
  project's own `_wayland_input.py`/`_wayland_keyboard.py` directly
  against a real nested KWin session: both immediately raise
  `ProtocolUnavailable`. So mouse click/drag/scroll and keyboard typing
  are **not** root-free on KDE at all; every one of those calls falls
  through to the existing `ydotool` fallback already in `linux.py`, with
  no code changes needed for this to work correctly. KWin does separately
  expose `/org/kde/KWin/EIS/RemoteDesktop`, the portal-standard
  libei-based remote-input mechanism, as a real, different root-free path
  -- not implemented here (a new wire protocol, out of scope for this
  pass).
- **`workspace.cursorPos` is read-only** -- confirmed live, assigning to
  it raises a script error. So, like Sway, there's no way to *set* the
  cursor's absolute position via KWin's own API; `move_mouse()` instead
  uses the same self-calibrating-ydotool technique Hyprland's own
  fallback uses, reading the real position back through `cursorPos`
  instead of `hyprctl cursorpos`. The full round-trip (send a calibration
  move, read the position back, confirm it matches) could **not** be
  meaningfully exercised in the nested-KWin-inside-Hyprland sandbox this
  was developed in: `ydotool` injects at the real kernel evdev level,
  which moved the *host* Hyprland session's cursor, not the nested KWin's
  internal one, since the nested window didn't have real pointer focus on
  the host desktop at the time this was tried. On a real (non-nested) KDE
  Plasma session, KWin IS the one compositor directly receiving
  `ydotool`'s injected events, so this is a property of the test sandbox,
  not of the technique -- but treat KDE cursor *positioning* specifically
  as unverified, even though cursor *reading* and everything else in this
  section are confirmed.

One more honest caveat: KDE/KWin detection (`_KDE_ACTIVE`, checking
`XDG_CURRENT_DESKTOP`) was exercised only against a bare `kwin_wayland`
binary launched directly for testing, not against a full Plasma session
started the normal way through `plasma-workspace`'s own session scripts
-- those scripts are what actually set that environment variable on a
real desktop, and that specific step hasn't been confirmed end-to-end.

## Written, not yet verified

- **The entire Windows backend** (`pyautogui` + `pywin32` + `uiautomation`
  for `find_elements()`), and its installer (`install.ps1`). All written
  against documented APIs and have CI coverage (the backend's unit tests
  run against the real packages, not just mocks; the installer's script
  is only syntax-checked by CI, never actually run), but nobody has run
  any of it against a real Windows desktop. `scripts/windows_smoke_test.py`
  exercises `find_elements()` too now; see README for how to use it.
- **The Lua-dispatch fallback** for customized Hyprland builds (seen on
  one machine's "caelestia" dotfiles). Reverse-engineered from that one
  case, unconfirmed elsewhere.
- **Scroll unit scaling** without `wlrctl` installed, and Windows
  multi-monitor DPI coordinate handling. Both best-effort, not
  independently confirmed.
- **The udev uaccess rule** `install.sh` installs to try to skip the
  `ydotoold` relogin step. The logic that detects which case you're in
  (grant worked vs. still needs a relogin) has been exercised on a
  machine where `/dev/uinput` was already accessible from prior setup,
  not on a genuinely fresh machine where the rule has to grant access for
  the first time. The underlying mechanism (`systemd-logind` + udev's
  `uaccess` tag) is a documented, real pattern (used by `xremap`,
  `BRLTTY`), not invented here, but this project's own install script
  applying it hasn't been confirmed end-to-end on a clean system yet.
  Matters less than it did when written, though: see "Root is no longer
  always required" above -- `ydotoold`/`/dev/uinput` access is now only
  needed for typing into XWayland apps, not for mouse or native-Wayland
  keyboard input.

## Published

- **PyPI**: `pip install claudehands` works -- published via trusted
  publishing (no token stored anywhere) when `v0.2.0` was tagged.
  Verified with a real install into a clean virtualenv straight from
  PyPI, not just the local build check.

## Not built yet

- **Nothing beyond this project's own repo has reviewed it.** No
  packaging on a distro's repos, no listing anywhere else. It's a
  standalone MCP server you point Claude Code at from source.

## The honest one-line version

If you're on Linux/Hyprland, this works and has been checked against
real windows. If you're on Linux/Sway, window management and root-free
mouse/keyboard are also checked against real windows, but cursor
*positioning* specifically (`move_mouse()`) isn't calibrated there and
confirmed not to land reliably, unlike on Hyprland -- see "Sway support"
above. If you're on Linux/KDE, window management is checked against
real windows, cursor *reading* works, and screenshots work through
Spectacle (checked on a headless KWin only), but neither mouse clicking/
dragging/scrolling nor keyboard typing are root-free (KWin doesn't
implement the Wayland protocols either needs), so both always use
`ydotool`, and cursor *positioning* specifically is unverified end-to-end
-- see "KDE support" above. If you're on Windows, you'd be the first
person to actually run it, which is useful information either way, so
please report back.
