# Changelog

All notable changes to this project are documented in this file.

## [Unreleased]

## [0.6.0] - 2026-12-25

### Added
- Hyprland: typing and key combos into XWayland windows without root,
  through `sendshortcut`. `ydotool` remains the fallback.
- `--read-only`: offer only tools that look at the screen.

### Changed
- Renamed from `claudehands` to `nimblehands`: package, command, MCP server
  name, `NIMBLEHANDS_DIR` and repository links. Remove an old registration
  with `claude mcp remove claudehands`.

### Fixed
- Hyprland 0.57: moving the pointer sent `hl.dsp.movecursor`, which doesn't
  exist, and silently fell back to `ydotool`. It now uses
  `hl.dsp.cursor.move`.
- Sway: `move_mouse()` lands where asked, without root. It used an
  uncalibrated `ydotool` move that missed.
- Scaled displays: screenshots are now taken in the same coordinates the
  mouse uses, so clicks aimed from them land.
- Windows: `screenshot()` could never work, because Pillow was missing.
- `install.sh`: works on Fedora (writes the `ydotool` user service), gets
  `uv` where the distro doesn't package it, and stops on GNOME.
- GNOME and other desktops get a clear "not supported" error.
- Docs: corrected claims about root-free mouse input, hypruse, Windows test
  coverage and Anthropic's platforms. Added a safety section.
- `screenshot()` now works on KDE, in all three modes (full screen, one
  window, region select). `v0.5.0` shipped with it broken: `grim` cannot
  capture KWin. KDE now uses its own screenshot tool, Spectacle, which has
  to be installed. It runs with a temporary settings folder, so it leaves
  your Spectacle settings and clipboard alone. Checked on a headless KWin
  6.8.4, not on a real Plasma desktop; see STATUS.md.
- `install.sh` now picks its tool list for the desktop it runs in. On KDE
  it installs Spectacle instead of `grim`, and on KDE and Sway it no longer
  asks for Hyprland.

### Changed
- `README.md`: added a platform support table covering Hyprland, Sway,
  KDE, and Windows, and noted that screenshot pixels don't match click
  coordinates on scaled displays.

## [0.5.0] - 2026-12-25

### Added
- KDE support (`backends/_kde.py`): window management (list, focus,
  close, move/resize checked against the window's own `moveable`/
  `resizeable` constraints, minimize/restore via KWin's native
  `minimized` property, maximize/restore via KWin's idempotent
  `setMaximize`, virtual-desktop switching, moving a window to a desktop
  without following) now works on KDE/KWin, dispatched from `linux.py`
  based on detecting KWin as the active compositor (`_KDE_ACTIVE`).
  KWin has no CLI IPC tool at all, so this goes through KWin's own
  scripting API over D-Bus, with results read back out of the systemd
  user journal -- confirmed live against a real nested KWin 6.8.4
  session, not assumed; see `_kde.py`'s own docstring for the full
  mechanism. `get_mouse_position()` also works on KDE (KWin's
  `workspace.cursorPos` is readable, unlike Sway). Confirmed live that
  KWin implements neither `zwlr_virtual_pointer_v1` nor
  `zwp_virtual_keyboard_v1`, so mouse and keyboard input are not
  root-free on KDE and fall through to the existing `ydotool` fallback
  automatically. See STATUS.md's "KDE support" section for exactly what
  was tested and what wasn't.

## [0.4.0] - 2026-12-25

### Added
- Sway support (`backends/_sway.py`): window management (list, focus,
  close, move/resize, minimize/restore via Sway's native scratchpad,
  maximize/restore via Sway's idempotent `fullscreen enable`/`disable`,
  workspace switching) now works on Sway, dispatched from `linux.py`
  based on detecting which compositor is actually running
  (`$SWAYSOCK`/`$HYPRLAND_INSTANCE_SIGNATURE`). The existing root-free
  mouse (`_wayland_input.py`) and keyboard (`_wayland_keyboard.py`)
  modules are reused unchanged, since Sway is also wlroots-based and
  speaks the same protocols -- confirmed live against a real nested Sway
  session, not assumed. Confirmed two real differences from Hyprland
  along the way: Sway errors (or silently changes units) on
  move/resize against a tiled window rather than silently no-opping, and
  Sway's IPC has no way at all to read or set the pointer's absolute
  position, so `get_mouse_position()` isn't offered on Sway
  (`SUPPORTS_CURSOR_QUERY = False`) and `move_mouse()` there is an
  uncalibrated best-effort rather than the self-calibrated path Hyprland
  gets. See STATUS.md's "Sway support" section for exactly what was
  tested and what wasn't.

## [0.3.1] - 2026-12-24

### Changed
- `STATUS.md`: confirmed, by installing hypruse 0.17.0 from PyPI and
  live-testing its own `type_text()` against a real XWayland `xterm`
  and a real native-Wayland `zenity --entry`, that hypruse's default
  code path (the real `wtype` binary) shares the same XWayland keycode
  garbling documented below for claudehands's own root-free keyboard
  path, rather than leaving it as an open question.

## [0.3.0] - 2026-12-24

### Added
- **Root is no longer always required for input.** Before this, every
  mouse/keyboard action went through `ydotool`, which needs root once
  (for `/dev/uinput` access) regardless of what you were doing. Now:
  mouse is root-free unconditionally, and keyboard is root-free against
  native Wayland windows. The only case still needing `ydotool`/root is
  typing into an XWayland window specifically -- see the two entries
  below for the implementation and live-testing behind each half, and
  `STATUS.md`'s "Root is no longer always required" section for the
  full breakdown of what's covered and what isn't.
- Root-free keyboard input for native Wayland windows, via a new
  `_wayland_keyboard.py`: a direct `zwp_virtual_keyboard_v1` client
  (stdlib `socket`/`struct` only, reusing `_wayland_input.py`'s
  low-level wire-framing helpers) that `type_text()`/`press_combo()`/
  `key_down()`/`key_up()` now prefer over ydotool. Uses the technique
  the competing project "hypruse" uses (confirmed by reading its source):
  a fresh, self-contained XKB keymap generated per `type_text()` call,
  where every keycode maps directly to the exact character wanted, plus
  a second long-lived keymap for named keys/modifier combos. Live-tested
  end-to-end against a real `zenity` entry field: typed text (letters,
  digits, punctuation, a Euro sign, an emoji) read back correctly from a
  screenshot, and `press_combo`'s ctrl+a / backspace correctly
  selected-and-replaced existing text. Also found and fixed a real bug
  during this work: the Wayland wire protocol's `key` request argument
  is an evdev scancode, which the compositor maps to an XKB keycode by
  adding 8, not the XKB keycode itself -- sending the XKB keycode
  unadjusted silently typed nothing, with no protocol error.

  This does **not** work against XWayland windows: live-testing against
  a real `xterm` found XWayland decodes key events against its own
  independent, already-loaded X11 keymap instead of the one uploaded via
  `zwp_virtual_keyboard_v1`, regardless of whether the keymap is swapped
  in place on a long-lived virtual-keyboard object or uploaded fresh on
  a brand-new one per call -- both produced the same class of garbled
  output. This is the same failure class already documented for `wtype`
  in linux.py's module docstring, now confirmed to be a more fundamental
  XWayland limitation rather than a stale-keymap-swap bug specific to
  wtype's technique. XWayland windows are therefore routed to ydotool
  automatically, via a new `_focused_window_is_xwayland()` helper that
  asks `hyprctl` which kind of surface currently has focus -- this keeps
  every XWayland app exactly as correct as before, while native Wayland
  apps (increasingly the common case) get the root-free path. See
  `STATUS.md` for how this is scoped, and `_wayland_keyboard.py`'s module
  docstring for the full technical account.
- Root-free mouse buttons and scroll, via a new `_wayland_input.py`: a
  direct `zwlr_virtual_pointer_v1` client (stdlib `socket`/`struct` only,
  no third-party dependency) that `click()`/`drag()` now prefer over
  ydotool for button press/release, and `scroll()` prefers as a second
  option when `wlrctl` isn't installed. No root, no `/dev/uinput`, no
  daemon -- an ordinary unprivileged Wayland client, the same approach the
  competing project "hypruse" uses for its own input (confirmed by
  reading its source, not just its README). Falls back to ydotool
  automatically if the compositor doesn't advertise the protocol, or if
  an established connection breaks mid-session. Absolute cursor
  positioning (`move_mouse()`) is untouched -- it already went through
  Hyprland's own root-free `movecursor` dispatch. Keyboard input stayed
  on ydotool entirely at the time this was written; this project had
  already found the sibling virtual-keyboard protocol unreliable against
  XWayland apps (see linux.py's module docstring), so replacing it needed
  its own independent live-testing effort, not a copy of this change --
  see the root-free keyboard entry above, added later in this same
  release, for how that effort turned out. Live-tested
  end-to-end against real apps: a real `zenity` dialog's button closed it
  when clicked through the new path; dragging across a real text field's
  contents and reading the clipboard back confirmed the expected text was
  actually selected; scrolling a real multi-line text view changed what
  was visibly on screen (`wlrctl` isn't installed on the dev machine, so
  this genuinely exercised the new path, not the `wlrctl` branch). See
  `STATUS.md` for how this is scoped there.
- Confirmed `v0.2.0`'s PyPI publish actually went live (trusted
  publishing fired for the first time on tagging it): `pip install
  claudehands` / `uvx claudehands` work for real now, verified with a
  clean-venv install straight from PyPI. Documented `uvx`-based MCP
  registration as an alternative to cloning in both the Linux and
  Windows manual-install sections, and updated `STATUS.md` accordingly.

### Fixed
- `pytest-windows` CI: four `_wayland_keyboard.py` tests exercised
  `set_keymap()`'s real unlink-while-open temp file idiom (the standard
  POSIX pattern for anonymous-ish memory backing), which Windows refuses
  to do -- you can't unlink a file another handle still has open there.
  Skipped those four on that runner rather than reworking a Unix idiom
  for a platform this module never actually runs on.

## [0.2.0] - 2026-12-24

### Added
- `install.sh`: a udev rule (`TAG+="uaccess"`) for `/dev/uinput`, so
  `ydotoold` usually gets access in the *current* session immediately via
  `systemd-logind`, instead of always requiring a logout/login. Not
  guaranteed on every systemd version/timing (the `uinput` kernel module
  can load lazily, racing the rule), so the script checks for real
  afterward and only tells you to relog if the immediate grant didn't
  take. The `input`-group membership stays as the durable fallback. No
  competitor found in the earlier research does even this much.
- `find_elements()` on Windows, via the `uiautomation` package (UI
  Automation's COM API). Same contract as the Linux/AT-SPI version:
  filter by role/name substring, get back absolute screen coordinates
  ready for `click_at()`/`move_mouse()`. Unlike AT-SPI on Wayland,
  UI Automation's `BoundingRectangle` is already absolute, so no
  window-position correction is needed. A depth/element cap guards
  against pathologically large or slow UIA trees. Role names are UI
  Automation's own vocabulary (e.g. "Button") and don't match AT-SPI's
  (e.g. "push button") -- not unified between platforms. Written against
  documented APIs; not yet run on a real Windows machine, like the rest
  of that backend. `scripts/windows_smoke_test.py` now exercises it too.
- PyPI packaging: classifiers, project URLs, a `readme` field, and a
  `publish.yml` workflow that builds and publishes on `v*` tags via PyPI
  trusted publishing (no stored token). Build and install both verified
  locally (`uv build`, then a clean install into a throwaway venv). Not
  live yet -- publishing needs a one-time trusted-publisher claim on
  pypi.org that only the project owner can do; see `STATUS.md`.
- `install.ps1`: a one-shot installer for Windows, mirroring `install.sh`.
  Installs `uv` if missing (via the official `astral.sh/uv` installer),
  clones/updates the repo, runs `uv sync`, self-tests, and registers the
  MCP server with Claude Code. No sudo/admin step or relogin needed, since
  `pyautogui`/`pywin32` don't need the special permissions `ydotoold` does
  on Linux. Like the rest of the Windows backend, written against
  documented PowerShell/`uv` behavior but not yet run on a real Windows
  machine. A new `powershell-syntax` CI job parses it on `windows-latest`
  to catch at least outright syntax errors.
- `install.sh`: real auto-install support for Debian/Ubuntu (`apt-get`)
  and Fedora (`dnf`), not just a printed hint. Hyprland itself is still
  left for the user to install by hand on those distros, since they don't
  reliably package it; everything else (`grim slurp ydotool wl-clipboard
  uv`) is installed automatically.
- `STATUS.md`: a plain, single-page breakdown of what's actually been
  verified against a real desktop vs. written-but-unproven (the Windows
  backend, other compositors) vs. not built at all (Windows
  accessibility) -- linked from the top of the README. Also set the
  GitHub repo description and topics (`mcp`,
  `model-context-protocol`, `claude`, `claude-code`,
  `desktop-automation`, `automation`, `wayland`, `hyprland`, `linux`,
  `windows`, `accessibility`, `screenshot`) for discoverability.
- `find_elements(address, role=None, name_contains=None)` (Linux/Hyprland
  only): the accessibility/element-query tool previously documented as a
  deliberate, deferred gap -- finds UI elements by AT-SPI role/name
  instead of guessing coordinates from a screenshot. Shells out to the
  *system* python3 (not claudehands's own uv-managed virtualenv) to run
  an embedded AT-SPI query script, since PyGObject (`gi`) is a system
  package tied to gobject-introspection/glib, not something pip-installable
  without system dev headers -- this mirrors how every other capability
  in `linux.py` reaches real system state, by shelling out to a real
  binary rather than importing a Python binding for it. Live-tested
  end-to-end against a real GTK dialog (`zenity`, launched with
  `GTK_MODULES=gail:atk-bridge`): found elements found via `role`/
  `name_contains` were fed straight into `click_at()`, and the clicks
  actually landed on and activated the right buttons -- not just
  "returned a plausible-looking number". Also discovered and worked
  around a real Wayland limitation along the way: AT-SPI's `SCREEN`
  coordinate type always reports `(0, 0)` as a window's origin on this
  Wayland/Hyprland setup (Wayland doesn't let a client query its own
  absolute screen position, unlike X11), so this uses `WINDOW` coordinates
  and adds the window's real on-screen position (from `hyprctl`, the
  same source `screenshot(window=...)` already uses) instead.
  No Windows equivalent yet -- UI Automation would be a separate,
  equally substantial effort, and is called out as such in the README
  rather than silently left out.
- `scripts/windows_smoke_test.py`: drives a disposable Notepad window
  through every function in `backends/windows.py` (window management,
  mouse, keyboard, clipboard, screenshots) on a real Windows desktop and
  prints a PASS/FAIL report, since CI's `windows-latest` runner has no
  real interactive desktop and can't catch a wrong on-screen result.
  Written to be run by any Windows user willing to report back via the
  "Platform confirmation" issue template -- this backend has never been
  run on real Windows by anyone.
- `[tool.pytest.ini_options] testpaths = ["tests"]`: pytest's default
  test-discovery pattern also matches `*_test.py` outside `tests/`,
  which meant adding `scripts/windows_smoke_test.py` made pytest try to
  import and collect it as a test module, crashing on its own
  Windows-only `sys.exit()` guard. Scoping discovery to `tests/` fixes
  that and is good practice regardless.
- README: documented the lack of an accessibility/element-query tool
  (find-by-label/role, as opposed to coordinate- and screenshot-based
  interaction) as a known, deliberate gap rather than a silent omission.
  AT-SPI (Linux) / UI Automation (Windows) would each be a substantial
  platform-specific surface of their own, not a small addition.
- `ruff` and `mypy` added to `dev` dependencies and a new `lint-python`
  CI job, flagged as missing by an independent quality review (type
  hints throughout `src/` with nothing actually enforcing them). Fixed
  the two real issues each found: two `subprocess.run()` calls without
  an explicit `check=` (ruff PLW1510), and `screenshot()` constructing
  `ImageContent` with the pydantic alias `mimeType=` instead of the
  field's real name `mime_type=` -- works at runtime either way, but
  only the field name type-checks without a plugin mypy doesn't have
  configured here.

### Fixed
- README: added the missing `release_all_keys()` entry to the tool list
  (previously only documented in the CHANGELOG and the tool's own
  docstring).
- CONTRIBUTING.md: removed a stale reference to `wtype`, which
  `linux.py` stopped using for keyboard input a while ago in favor of
  `ydotool`.

### Changed
- `[tool.mypy]` now sets `disallow_untyped_defs = true`, so the type
  hints already throughout `src/` are actually enforced rather than
  decorative -- a second review pass pointed out mypy's lack of any
  strictness flags as a real gap. Fixed the 3 defs it caught missing an
  annotation (`backends/_common.py`'s `waypoints()`, `backends/windows.py`'s
  `EnumWindows` callback, `backends/__init__.py`'s `get_backend()`).
  Stopped short of full `--strict`, which would also require typing the
  backend-selection module boundary itself (`get_backend()` returning a
  plain module means everything downstream looks like `Any` to mypy) --
  a larger, separate change.
- Added a `pytest-windows` CI job (`windows-latest`) alongside the
  existing Linux one. The real `pywin32`/`pyautogui` packages get
  installed there (they're `sys_platform == 'win32'` dependencies), so
  the Windows backend's tests now also run against the real packages'
  actual call signatures, not only the `MagicMock` stubs
  `tests/conftest.py` substitutes for the Linux job. Still doesn't
  exercise a real desktop (the tests monkeypatch every OS call either
  way) -- it catches a renamed/removed pywin32 attribute, not a wrong
  on-screen result.

## [0.1.0] - 2026-12-24

First tagged release. Everything below accumulated during initial
development; nothing before this point was ever released as a version
other than `master`. Entries are grouped by type (Added/Changed/Fixed)
rather than by which review round found them, newest first within each
group.

### Added
- `release_all_keys()`: a recovery tool that releases every key/combo
  still held via `key_down()` that hasn't been matched with a `key_up()`
  yet. For when a session gets interrupted mid-hold and a key would
  otherwise stay stuck down for the rest of the desktop session.
- `scroll()`/`scroll_at()` and `screenshot()`/`move_mouse()` docstrings
  now note that scroll-amount units and multi-monitor coordinates can be
  environment/DPI-dependent, so a caller knows to sanity-check rather
  than assume a fixed scale.
- Test coverage for previously-untested passthroughs: `active_window`,
  `close_window`, `focus_window`, `minimize/maximize/restore_window`,
  `move_window`, `resize_window`, `drag`, `type_text`, `get_clipboard`,
  `screenshot` (server.py), and `list_windows`/`active_window`/
  `close_window`/`move_window`/`resize_window`/`focus_window` (the
  Windows backend).
- A pytest unit test suite (`tests/`) covering both backends' pure logic
  (argument building, validation, fallback behavior, calibration caching,
  stepping) and server.py's tool-level composition, plus a `test` CI
  workflow that runs it on every push/PR touching `src/`, `tests/`, or
  `pyproject.toml`. Everything is driven by monkeypatching the single
  subprocess choke point (`linux._run`) or the relevant `pyautogui`/
  `pywin32` calls (the latter stubbed into `sys.modules` for CI, which
  doesn't have real Windows APIs), so none of it needs a real compositor,
  `ydotoold`, or Windows to run. Addresses the single biggest gap flagged
  by an independent code-quality review: zero automated tests/Python CI
  up to this point.
- `paste_text(text, shortcut="ctrl+v")` (both backends, plus the matching
  `mods`/`target` parameters on the underlying backend functions): lets
  the paste keystroke itself be overridden, for apps (e.g. some terminal
  emulators) where plain ctrl+v already means something else.
- Gap-filling tools identified by an 8-agent necessity/gap audit, on both
  backends unless noted:
  - `minimize_window`, `maximize_window`, `restore_window`: first-class
    window-state tools (previously only buildable on Linux by combining
    `switch_workspace`/`set_window_workspace`, and missing entirely on
    Windows). Verified live on Linux: minimizing moves the window to
    `special:minimized` and restoring brings it back to its original
    workspace.
  - `key_down(combo)` / `key_up(combo)`: hold a key/combo without an
    immediate release, instead of only the atomic press-release `key()`
    allowed.
  - `get_mouse_position()`: read back the cursor's current coordinates.
  - `get_clipboard()`: read clipboard text (previously write-only via
    `paste_text`).
  - `wait(seconds)`: pause between chained tool calls.
  - `find_window(title_contains, class_contains)` / `wait_for_window(...)`:
    filter/poll for a window by title or class substring, instead of
    parsing `list_windows()` JSON by hand every time.
  - `screenshot(window=...)`: capture just one window instead of the
    whole screen.
  - `scroll`/`scroll_at` gain `horizontal` support (Left/Right-arrow
    fallback on Linux without `wlrctl`, `pyautogui.hscroll` on Windows);
    `scroll_at(x, y, amount, horizontal)` moves the mouse first so you
    don't need a separate `move_mouse` call.
  - `click`/`click_at` gain a `clicks` parameter (default 1) for
    triple-click and beyond; `double` is kept working as shorthand for
    `clicks=2`.
  - `list_workspaces()` (Linux/Hyprland only).
- `drag(x1, y1, x2, y2, button, steps)` on both backends: press, move
  through intermediate positions, release. For drag-and-drop, sliders,
  canvas drawing, and drag-selecting text.
- Fuller desktop control on Linux/Hyprland: `switch_workspace`,
  `set_window_workspace`, `toggle_floating`, `move_window`,
  `resize_window`, `close_window`, and clipboard-based `paste_text`.
  All verified live against real windows, including the Lua-dispatch
  fallback this machine's Hyprland build needs for every one of the
  new window-management calls.
- `close_window`, `move_window`, `resize_window`, and `paste_text` on
  Windows too (untested on real Windows, like the rest of that backend).
- `CHANGELOG.md`.
- `CODEOWNERS`.
- `CONTRIBUTING.md`.
- MIT license.
- ShellCheck CI for `install.sh`, with a lint status badge in the README.
- Scroll support on Linux, via `wlrctl` where available, falling back to
  Page-Up/Page-Down keypresses otherwise. Verified against a real app.
- Windows backend (`pyautogui` + `pywin32`). Untested on real Windows.
- One-command installer script (`install.sh`) for Linux.
- Initial release: Wayland/Hyprland desktop-control MCP server, using
  `grim`/`slurp`, `ydotool`, `wtype`, and `hyprctl` to give Claude Code
  screenshot, window, mouse, and keyboard control on Linux/Wayland.

### Changed
- `drag()`'s waypoint-stepping math (computing the intermediate points
  between the start and end position) was duplicated verbatim between
  the Linux and Windows backends, with nothing enforcing they stay in
  sync. Extracted into a shared `backends/_common.py` helper used by
  both.

### Fixed
- Found via the same 5-agent review, a second pass addressing the
  remaining findings:
  - Linux: `_focused_monitor()` raised an opaque `IndexError` if
    `hyprctl monitors -j` ever reported zero monitors (e.g. mid-sleep
    on a laptop). Now raises a clear `RuntimeError` instead.
  - Linux: `move_window()`/`resize_window()` dispatched successfully and
    returned `"ok"` even on a tiled window, where Hyprland itself silently
    ignores the pixel move/resize -- misleading an LLM caller into
    thinking the window visibly moved. Both now check `floating` first
    (via `_client_info()`) and report that the dispatch had no visible
    effect and to call `toggle_floating()` first, if the window is tiled.
    Verified live against a real tiled window.
  - `install.sh` rewritten: checks for `git` up front; calls `sudo -v`
    once, before any step that might need it, instead of letting a
    mid-script `sudo pacman` prompt catch the user by surprise after
    they thought the one sudo prompt was already behind them; handles a
    pre-existing non-git install directory and a failed `systemctl
    enable` with a clear message instead of a raw crash; and runs an
    actual self-test (a real `screenshot()` + `list_windows()` call)
    instead of only a `ydotool mousemove`, which proved nothing about
    whether `grim`/`hyprctl`/the Python package itself actually work.
  - README: reframed the top of the file to state plainly that Linux is
    verified and Windows is untested on a real machine, rather than
    presenting both with equal weight -- flagged by a review agent as
    likely to mislead a skimming reader. Windows install section now
    lists its prerequisite before the install command (not after) and
    ends with a real verification step (`list_windows()` via Python)
    instead of nothing.
- Found via 5 parallel independent review agents auditing setup, code
  quality, LLM tool-usability, security, and launch readiness:
  - Linux: `restore_window()` only ever moved the window back to the
    active workspace, so it never actually undid `maximize_window()`
    despite both functions' own docstrings explicitly claiming it did --
    calling maximize then restore left the window silently stuck
    maximized. Minimize and maximize are independent states in Hyprland
    (a window can be either, both, or neither), so `restore_window()` now
    checks the window's real current state (via a new `_client_info()`
    helper, also used to de-duplicate `screenshot(window=...)`'s lookup)
    and undoes whichever applies. Verified live: maximize flips
    `fullscreen` 0->1, restore now correctly flips it back 1->0.
  - Linux: `type_text()` passed the typed string straight to `ydotool
    type` with no `--` separator (unlike `paste_text()`'s `wl-copy` call,
    which already had one) -- confirmed live that a leading-dash string
    like `"-n"` gets parsed as a ydotool flag and silently fails to type
    anything, printing ydotool's own usage text instead. Fixed by adding
    the same `--` separator.
  - Windows: `focus_window()` always returned `"ok"`, even though its own
    comment already noted `SetForegroundWindow` can silently no-op under
    Windows' foreground-lock restriction. Now checks that call's own BOOL
    return value and reports honestly when the window was shown but may
    not have actually gained focus, instead of a blanket false positive.
- Found via a follow-up pass addressing lower-priority findings an earlier
  review round had logged but not yet acted on:
  - Linux: the comma-injection guard added to `set_window_workspace`
    wasn't applied to `move_window`/`resize_window`, which build the
    identical vulnerable pattern (`f"exact {x} {y},address:{address}"`) --
    a literal comma in `address` would have silently corrupted the
    dispatch into a different command instead of erroring. Now validated
    consistently via `_check_dispatch_arg()` on all three.
  - Linux: `_lua_str()` only escaped backslash and single-quote; a literal
    newline, carriage return, or NUL byte in a workspace name or address
    would have produced an invalid Lua string literal (or worse) instead
    of a clean error. Now escapes all of them.
  - Linux: `_cursorpos()` parsed `hyprctl cursorpos`'s output with a bare
    `.split(",")`, fragile to minor output-format drift. Now parsed with a
    small regex that tolerates extra whitespace and negative coordinates,
    and raises a clear `RuntimeError` instead of an opaque `ValueError` if
    the output doesn't parse at all.
  - Linux: `_focused_monitor()` silently fell back to `monitors[0]` if no
    monitor reported itself focused -- wrong on a multi-monitor setup
    whenever the first-listed monitor isn't the one in use. Now falls back
    to whichever monitor's bounds actually contain the current cursor
    position first, before giving up and using `monitors[0]`.
  - Linux: the ydotool coordinate-scale calibration (`_calibrate_ydotool_scale`)
    cached its result for the whole process, so a monitor swap or
    resolution change mid-session would silently keep using a now-wrong
    ratio. Now keyed on the focused monitor's name + resolution, so a
    change invalidates the cache and triggers a fresh calibration.
  - Linux: `key()`/`press_combo()`/`key_down()`/`key_up()` had no way to
    represent a literal `+` character, since `+` itself separates combo
    parts in the input syntax. Added a `"plus"` key name (mapped to the
    dedicated numpad-plus evdev code) as the escape hatch, e.g.
    `"ctrl+plus"`.
  - Linux: `screenshot(region=True)`'s `slurp` call used the default 10s
    subprocess timeout, which could abort a human who was still dragging
    out a region selection. Interactive region selection now has no
    timeout.
  - Windows: `drag()`'s `steps` parameter controlled `pyautogui.dragTo`'s
    `duration` only, not the actual number of intermediate points sent --
    a contract mismatch with the Linux backend, where `steps` is the
    number of waypoints the pointer visibly passes through. Rewritten to
    step manually (mouseDown, N `moveTo` calls, mouseUp in a `finally`,
    matching Linux's drag() contract exactly, including releasing the
    button even if an intermediate move raises).
- Found via a 20-agent parallel code review:
  - Linux: `drag()` no longer leaves the virtual mouse button held down
    if an intermediate `move_mouse()` call raises (e.g. a transient
    hyprctl/ydotool failure); the release now happens in a `finally`.
  - Linux: `move_mouse()`'s fallback to ydotool now also triggers on
    `subprocess.TimeoutExpired`, not just `RuntimeError`, so a hung
    `hyprctl dispatch movecursor` call still falls back instead of
    propagating uncaught.
  - Windows: `list_windows()`'s `EnumWindows` callback now returns `True`;
    pywin32 treats a falsy return as "stop enumeration" and raises, which
    would have cut `list_windows()` off after the first window (or
    errored outright) on a real Windows run.
  - `install.sh`: added the missing `hyprctl` -> `hyprland` pacman package
    mapping. Without it, a fresh machine missing `hyprctl` would fail the
    one-command install with `error: target not found: hyprctl`, since
    `hyprctl` isn't itself a package name.
  - `README.md`: the Lua-dispatch limitations bullet now includes
    `move_mouse()`, and a new bullet documents the ydotool self-calibration
    fallback and its one-calibration-per-process caveat.
- Linux: `move_mouse` (and everything built on it: `click_at`, `drag`)
  now prefers Hyprland's own `movecursor` dispatcher instead of
  `ydotool mousemove -a`. Live testing found ydotool's absolute
  positioning landing roughly 2x off from the requested coordinate on
  this project's own dev machine (asking for (400, 400) landed the
  cursor at (801, 801), confirmed via `hyprctl cursorpos`), matching
  independent reports elsewhere that ydotool's absolute mode is
  unreliable on Wayland. Falls back to a self-calibrating ydotool call
  (measures the actual ratio once per process via a reference move,
  then corrects for it) when hyprctl's dispatch isn't available, e.g. a
  non-Hyprland compositor, or a Hyprland build whose Lua dispatch
  wrapper doesn't expose a cursor-move equivalent.
- Linux: keyboard input (`type_text`, `key`, and the Page-Up/Page-Down
  scroll fallback) now goes through `ydotool` instead of `wtype`. Live
  testing found `wtype` delivers the wrong character to XWayland clients
  (confirmed against a Wine game and plain `xterm`: real focus confirmed
  via `hyprctl`, `wtype` exited 0, but the wrong/empty byte arrived) while
  working on native Wayland clients. `ydotool` was verified correct
  against both. `install.sh` and the README's dependency list no longer
  mention `wtype`; `wl-clipboard` (needed by `paste_text`) was added to
  both instead.
