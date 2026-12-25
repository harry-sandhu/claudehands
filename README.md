# nimblehands

[![lint](https://github.com/harry-sandhu/nimblehands/actions/workflows/lint.yml/badge.svg)](https://github.com/harry-sandhu/nimblehands/actions/workflows/lint.yml)
[![test](https://github.com/harry-sandhu/nimblehands/actions/workflows/test.yml/badge.svg)](https://github.com/harry-sandhu/nimblehands/actions/workflows/test.yml)
[![release](https://img.shields.io/github/v/release/harry-sandhu/nimblehands)](https://github.com/harry-sandhu/nimblehands/releases/latest)
[![PyPI](https://img.shields.io/pypi/v/nimblehands)](https://pypi.org/project/nimblehands/)
[![license](https://img.shields.io/github/license/harry-sandhu/nimblehands)](LICENSE)

A desktop-control MCP server for Claude Code, on **Linux (Wayland/Hyprland
or Sway): verified**, **KDE/KWin: partial**, and
**Windows: experimental, untested on a real Windows machine**. **GNOME is
not supported.** This project was called `claudehands` up to version 0.5.0.
Anthropic's own "computer use" runs on macOS and Windows and is closed
source; this is an open one that also runs on Linux. See
[STATUS.md](STATUS.md) for a plain breakdown of what's actually been
verified vs. written-but-unproven vs. not built yet (Sway's and KDE's own
caveats, like KDE's unverified cursor positioning and lack of root-free
input, are there too -- neither is identical to the Hyprland support).

- **Linux**: native Wayland tools (`grim`/`slurp`, `ydotool`, `hyprctl`,
  `wl-clipboard`, and Spectacle in place of `grim` on KDE) instead of
  X11-only ones like `xdotool`/`scrot`. The backend that's actually been run and verified end-to-end (launching an
  app, screenshotting it, clicking in it).
- **Windows**: `pyautogui` + `pywin32`. Written against their documented
  APIs but never run on a real Windows machine; see the callout below
  before relying on it.

The backend is picked automatically at runtime based on the OS, using the
same tool names and arguments on both, modulo the platform differences
called out throughout this README.

> **Windows support is untested on a real Windows machine.** It was
> written against `pyautogui`/`pywin32`'s documented APIs but hasn't been
> run for real yet. If you try it on Windows, issues (key-name mismatches,
> `SetForegroundWindow` being blocked by Windows' foreground-lock rules,
> multi-monitor DPI scaling on screenshots) are expected. Please open an
> issue with what broke, ideally the first real-world confirmation either
> way for that platform.

## Platform support

| | Hyprland | Sway | KDE (KWin) | Windows (untested) |
|---|---|---|---|---|
| Window management | Yes | Yes | Yes | Written |
| Workspaces | Yes | Yes | Yes (virtual desktops) | No |
| Toggle floating | Yes | Yes | Not applicable | Not applicable |
| Screenshots | Yes | Yes | Yes, through Spectacle | Written, no region select |
| Mouse buttons without root | Yes | Yes | No, uses `ydotool` | Not applicable |
| Typing without root | Yes | Native Wayland windows | No, uses `ydotool` | Not applicable |
| Move cursor to a position | Yes | Yes | Unverified | Written |
| Read cursor position | Yes | No | Yes | Written |

"Yes" means checked against a real running session (nested or headless,
for Sway and KDE). "Written" means the code exists but has never been run on a real
Windows machine. GNOME and other desktops are not supported. Details are in [Known limitations](#known-limitations)
and [STATUS.md](STATUS.md).

## Tools it exposes

- `screenshot(region=False, window=None)`: capture the screen, or just one
  window's current geometry if `window` (an address) is given (region
  selection is Linux-only, via `slurp`)
- `list_windows()` / `active_window()` / `focus_window(address)`: window
  introspection and focus
- `find_window(title_contains=None, class_contains=None)`: filter
  `list_windows()` by a case-insensitive substring match, instead of
  parsing its JSON yourself
- `wait_for_window(title_contains=None, class_contains=None, closed=False, timeout=10.0)`:
  poll until a matching window appears (or, with `closed=True`,
  disappears), or raise `TimeoutError`
- `close_window(address)`: close a window
- `minimize_window(address)` / `maximize_window(address)` / `restore_window(address)`:
  first-class window-state tools. On Hyprland, minimize moves the window
  to a special workspace (there's no native minimize concept) and
  maximize *toggles* Hyprland's fullscreen dispatch (calling it twice
  un-maximizes, since there's no separate un-maximize dispatch); on Sway,
  minimize uses Sway's own native scratchpad instead, and maximize
  (`fullscreen enable`) is idempotent, same as Windows; on KDE, both are
  KWin's own native `minimized` property and idempotent `setMaximize`
  call; on Windows these are real `SW_MINIMIZE`/`SW_MAXIMIZE`/`SW_RESTORE`
  calls.
- `move_window(address, x, y)` / `resize_window(address, width, height)`:
  reposition/resize a window. On Hyprland and Sway these only have a
  visible effect on a *floating* window (see `toggle_floating` below),
  matching each compositor's own tiled/floating distinction. KDE has no
  such distinction at all (every window is floating-by-default, like
  Windows'); there, these only have a visible effect if the window itself
  reports `moveable`/`resizeable` (e.g. a fixed-size dialog won't resize).
- `toggle_floating(address)`: tiled ↔ floating (Hyprland and Sway only;
  not offered on KDE, which has no such per-window state, or on Windows,
  where windows are always effectively floating)
- `switch_workspace(workspace)`: switch the active workspace; `workspace`
  can be a number (`"3"`), a relative move (`"+1"`, `"-1"`, Hyprland/Sway
  only), a special-workspace name (`"special:foo"`, Hyprland only), or a
  KDE virtual desktop's number or name (Linux only; Windows has no
  equivalent exposed via `pywin32`)
- `set_window_workspace(address, workspace)`: move a window to a
  workspace without following it there (Linux only)
- `list_workspaces()`: list all workspaces as JSON (Linux only)
- `find_elements(address, role=None, name_contains=None)`: find UI
  elements inside a window by accessibility role and/or name (both
  case-insensitive substrings) instead of guessing coordinates from a
  screenshot; returns `{role, name, at, size}` with `at`/`size` already
  in absolute screen coordinates, ready for `click_at`/`move_mouse`.
  On Linux, via AT-SPI, and only for apps that expose an AT-SPI
  accessibility tree. On Windows, via UI Automation. Role names are
  platform-specific accessibility vocabularies (AT-SPI's "push button"
  vs. UI Automation's "Button") and aren't unified between the two; see
  Known limitations
- `get_mouse_position()`: the cursor's current absolute coordinates, e.g.
  to verify a `move_mouse`/`drag` actually landed where requested. Not
  available on Sway: its IPC has no way to read the pointer's position
  at all (unlike Hyprland), so this tool isn't registered there. Works
  on KDE too (KWin's `workspace.cursorPos` is readable) -- see Known
  limitations.
- `move_mouse(x, y)` / `click(button, double, clicks)` / `click_at(x, y, button, double, clicks)`:
  mouse control; `clicks` (default 1) supports triple-click and beyond,
  `double` is kept as shorthand for `clicks=2`
- `drag(x1, y1, x2, y2, button, steps)`: press, move through `steps`
  intermediate positions, then release; for drag-and-drop, sliders, canvas
  drawing, or drag-selecting text
- `type_text(text)` / `key(combo)`: keyboard input via simulated
  keystrokes
- `key_down(combo)` / `key_up(combo)`: press and hold a key/combo without
  releasing it (e.g. to hold an arrow key while screenshotting continuous,
  held-key-driven behavior), then release it later with the same combo
  string
- `release_all_keys()`: release every key/combo still held via
  `key_down()` that hasn't been matched with a `key_up()` yet; a recovery
  tool for when a session gets interrupted mid-hold and a key would
  otherwise stay stuck down for the rest of the desktop session
- `paste_text(text, shortcut="ctrl+v")`: set the clipboard and paste
  instead of typing keystroke-by-keystroke; faster and more reliable for
  long text or special characters, but overwrites the current clipboard
  and won't work in fields that block paste (e.g. some password fields).
  `shortcut` overrides the paste keystroke itself, for apps where plain
  ctrl+v means something else (e.g. some terminal emulators use
  `"ctrl+shift+v"`).
- `get_clipboard()`: read the current clipboard contents as text
- `wait(seconds)`: pause before the next tool call, for pacing chained UI
  actions
- `scroll(amount, horizontal=False)` / `scroll_at(x, y, amount, horizontal=False)`:
  mouse wheel, vertical or horizontal, at the current position or at
  `(x, y)`. On Windows, via `pyautogui`. On Linux, real wheel events via
  `wlrctl` if it's installed (AUR, not in official Arch repos:
  `yay -S wlrctl`); otherwise falls back to Page-Up/Page-Down (vertical)
  or Left/Right-arrow (horizontal) keypresses, which move focused
  content but aren't true wheel events; see Known limitations.

## Install

### Linux (one command)

```bash
curl -fsSL https://raw.githubusercontent.com/harry-sandhu/nimblehands/v0.6.0/install.sh | bash
```

This checks for `git` first, clones the repo, installs missing dependencies
via `pacman`, `apt-get`, or `dnf` (whichever it finds), runs `uv sync`,
sets up `ydotoold`, runs a self-test (screenshot + window listing, to prove
`grim`/`hyprctl`/the Python package actually work, not just that the
script didn't error), and registers the MCP server with Claude Code at
user scope. One package it will not install for you on Debian/Ubuntu or
Fedora: Hyprland itself. Those distros don't reliably package it, so if
`hyprctl` is missing the script stops and points you at
[Hyprland's own install docs](https://wiki.hyprland.org/Getting-Started/Installation/)
rather than guessing a package name that might not exist on your release.

One thing it genuinely cannot always do for you, because it depends on
your system, not this script's choice: it may ask for your **sudo
password**, at most once in practice (the script asks upfront if anything
below needs it, and sudo caches that for the rest of the run), to install
missing packages, install a udev rule, and/or add you to the `input`
group (needed so `ydotoold` can use `/dev/uinput`).

That udev rule (`TAG+="uaccess"`) is there specifically to avoid the
traditional next step: logging out and back in before group membership
takes effect. It usually grants the current session `/dev/uinput` access
immediately instead, via `systemd-logind` -- but that depends on your
systemd version and whether the `uinput` kernel module was already
loaded, so it isn't guaranteed. The script checks for real which case
you're in and tells you at the end:

- If it says no relogin is needed, mouse/keyboard input should already
  work. Verify it:
  ```bash
  ydotool mousemove -a 100 100   # cursor should jump; no error printed
  ```
- If it says to log out and back in, do that first, then run the same
  command above afterward.

Then open `/mcp` in Claude Code and confirm `nimblehands` shows Connected.

**Optional, for `find_elements()`:** install `at-spi2-core` and
`python-gobject` (pacman; most distros ship equivalents, e.g.
`python3-gi` + `at-spi2-core` on Debian/Ubuntu). This isn't installed by
the script above since it's heavier than the rest and only one tool
needs it. It's checked against the *system* Python, not nimblehands's
own virtualenv (see the comment above `find_elements()` in
`backends/linux.py` for why), so no `uv sync` is needed for it.

#### Manual install (Linux)

If you'd rather see every step (or aren't on Arch), do it by hand. This
simpler version always needs the relogin; the one-command installer
above additionally tries a udev rule to skip it, but that's an
optimization, not a requirement:

```bash
git clone https://github.com/harry-sandhu/nimblehands.git
cd nimblehands
uv sync
sudo usermod -aG input $USER
systemctl --user enable --now ydotool.service
# log out and back in
claude mcp add nimblehands --scope user -- uv --directory "$(pwd)" run nimblehands
```

nimblehands is also on PyPI, so instead of cloning, you can register it
directly via `uvx` (no local checkout needed):

```bash
claude mcp add nimblehands --scope user -- uvx nimblehands
```

This only replaces getting the Python package itself.
`grim`/`slurp`/`ydotool`/`hyprctl` (on KDE: Spectacle instead of `grim`,
and no `hyprctl`) and the `input` group/udev setup from
above are still on you either way -- `uvx`/`pip` can't install system
packages or touch `/dev/uinput` permissions.

### Windows

```powershell
irm https://raw.githubusercontent.com/harry-sandhu/nimblehands/master/install.ps1 | iex
```

This checks for `git`, installs `uv` if it's missing (via the official
`astral.sh/uv` installer), clones the repo, runs `uv sync`, runs a
self-test, and registers the MCP server with Claude Code at user scope.
No sudo/admin step or relogin is needed on Windows: `pyautogui`/`pywin32`
don't need the special permissions that `ydotoold` does on Linux. Expect
to debug something anyway (see the untested-software warning above): this
script itself has never been run on a real Windows machine, only written
against documented PowerShell/`uv` behavior.

#### Manual install (Windows)

If you'd rather see every step:

Requires **Python 3.12+** and **`uv`** on PATH first.

```powershell
git clone https://github.com/harry-sandhu/nimblehands.git
cd nimblehands
uv sync
claude mcp add nimblehands --scope user -- uv --directory "$PWD" run nimblehands
```

nimblehands is also on PyPI, so instead of cloning, you can register it
directly via `uvx` (no local checkout needed):

```powershell
claude mcp add nimblehands --scope user -- uvx nimblehands
```

Verify the Python package itself works before relying on it through Claude
Code: this doesn't touch Claude Code or the MCP registration, just proves
`pyautogui`/`pywin32` and the package import correctly on your machine:

```powershell
uv run python -c "from nimblehands.backends import windows; print(windows.list_windows())"
```

That should print a JSON list of your open windows. If it does, open `/mcp`
in Claude Code and confirm `nimblehands` shows Connected.

For a much more thorough check, run the smoke test:

```powershell
uv run python scripts/windows_smoke_test.py
```

It drives a disposable Notepad window through every function in the
Windows backend (window management, mouse, keyboard, clipboard,
screenshots) and prints a PASS/FAIL report. This is the single most
useful thing anyone can contribute right now: nobody outside the
original dev's Linux machine has ever run this backend, so a report
either way (it worked / here's what broke) directly improves this
section. Paste the script's output, plus the two screenshots it saves,
into a new issue using the "Platform confirmation" template:
https://github.com/harry-sandhu/nimblehands/issues/new/choose.

If something breaks at any step above, please open an issue regardless;
this is the one platform with no confirmed working install yet.

## Safety

This lets an AI see your screen and use your mouse and keyboard, with the
same access you have.

- Text on screen (a web page, an email, a chat message) can contain
  instructions aimed at the AI. Watch what it does when the screen shows
  content from people you don't trust.
- Close or lock password managers, banking pages and private chats first.
  Screenshots and clipboard contents are sent to the model.
- For a read-only server, add `--read-only` to the command you register:
  `claude mcp add nimblehands --scope user -- uvx nimblehands --read-only`.
  It then offers only tools that look (screenshots, window and workspace
  lists, `find_elements`): nothing that clicks, types, changes windows or
  reads the clipboard. Screenshots are still sent to the model.

## Known limitations

- Linux: tested under Hyprland and (separately, less extensively) Sway
  and KDE/KWin. Window management, root-free mouse click/drag/scroll, and
  root-free keyboard input on Sway were all confirmed against a real
  nested Sway session -- see STATUS.md's "Sway support" section for
  exactly what was tested and two real surprises found there
  (tiled-window move/resize behaving differently than Hyprland, and no
  way at all to read or set the cursor's absolute position via Sway's
  IPC, unlike Hyprland's `cursorpos`/`movecursor`). KDE's window
  management was likewise confirmed against a real nested KWin session,
  but KDE has no root-free mouse/keyboard path at all (see the bullet
  below) -- see STATUS.md's "KDE support" section. Other wlroots
  compositors beyond Hyprland/Sway, and non-KWin KDE setups, haven't
  been tried; `grim` only works where the compositor supports its screen
  capture protocols (KWin doesn't, so Spectacle is used there), and `ydotool` goes
  through `/dev/uinput` directly, so it's compositor- and
  X11-vs-Wayland-agnostic. An earlier version used `wtype` for keyboard
  input instead; it was replaced after live testing showed it delivers
  the wrong character to XWayland clients (confirmed against both a Wine
  game and plain `xterm`: `hyprctl` showed real focus and `wtype` exited
  0, but the receiving app got empty/wrong bytes instead of what was
  sent) while working fine on native Wayland clients. `ydotool` was
  verified correct against both.
- Linux: on KDE, `screenshot()` needs Spectacle, KDE's own screenshot
  tool, because `grim` can't capture KWin. Not every Plasma install has it.
  It has been checked on a headless KWin 6.8.4 with Spectacle 6.8.4, not on
  a real Plasma desktop and not on older Plasma 6 releases.
- Linux: screenshots are taken at the size `move_mouse()`/`click_at()` use,
  so on a scaled display they have less detail than the screen itself.
  Checked on Hyprland at 160% and on KDE at 150% and 200%; Sway uses the
  same `grim` option as Hyprland but wasn't re-run.
- Linux: KDE has no root-free mouse or keyboard path at all -- confirmed
  live by running this project's own `_wayland_input.py`/
  `_wayland_keyboard.py` directly against a real nested KWin session:
  both immediately raise (KWin implements neither
  `zwlr_virtual_pointer_v1` nor `zwp_virtual_keyboard_v1`). Every
  click/drag/scroll/type call on KDE falls through to `ydotool`
  automatically. `move_mouse()` there uses a self-calibrating `ydotool`
  correction (like Hyprland's fallback), reading the real position back
  via KWin's own `workspace.cursorPos`, but the full round-trip couldn't
  be meaningfully exercised in the nested-session sandbox this was
  developed in -- see STATUS.md's "KDE support" section. Treat cursor
  *positioning* as unverified on KDE even though cursor *reading* and
  window management are confirmed.
- Linux: `scroll()` only sends a real wheel event if `wlrctl` is installed
  (it's AUR-only, not pulled in by `install.sh`). Without it, `scroll()`
  falls back to Page-Up/Page-Down keypresses. This won't do anything in an
  app that only reacts to actual scroll input (e.g. some canvases), and
  moves a full page per unit of `amount` rather than one wheel notch. The
  Page-Up/Page-Down fallback (no `wlrctl` installed) has been verified
  against a real app: in Firefox, `scroll(-3)` paged down three screens and
  `scroll(2)` paged back up two, confirming positive = up / negative = down.
  The `wlrctl` path itself (unit scaling, sign convention) is still an
  unverified best-effort guess from its docs; nothing here had `wlrctl`
  installed to test against.
- Linux: `focus_window()`, `switch_workspace()`, `set_window_workspace()`,
  `toggle_floating()`, `move_window()`, `resize_window()`, `close_window()`,
  and `move_mouse()` all try Hyprland's plain-string dispatch first
  (e.g. `hyprctl dispatch focuswindow address:...`), which older releases
  accept. Hyprland 0.57 reads every config as Lua and rejects that with an
  `hl.dispatch(...)` error; these functions then retry with the matching
  `hl.dsp.*` Lua call (`backends/linux.py`'s `_dispatch()`). The Lua calls
  were run against Hyprland 0.57.2.
- Linux: `move_mouse()` (and everything built on it: `click_at()`, `drag()`)
  prefers Hyprland's cursor dispatcher (`movecursor`, or `hl.dsp.cursor.move`
  on 0.57+) for pixel-accurate positioning.
  If that dispatch fails, it falls back to `ydotool`
  with a self-calibration step: `ydotool`'s own absolute positioning was
  found to land ~2x off the requested coordinate on this project's dev
  machine, so the fallback measures the real ratio (via a reference move
  checked against `hyprctl cursorpos`) and corrects for it. This assumes a
  roughly constant, linear ratio and caches it per monitor (name +
  resolution), recalibrating automatically if the focused monitor or its
  resolution changes mid-session. Sway doesn't use this: `move_mouse()`
  there places the pointer through the root-free virtual pointer, which was
  checked to land on the exact pixel on a headless Sway with one and two
  outputs. `ydotool` is only its fallback. Sway has no way to read the
  cursor's position back, so `get_mouse_position()` isn't offered there.
- Linux: typing into an XWayland window on Hyprland goes through Hyprland's
  `sendshortcut`, without root. It was checked on Hyprland 0.57.2 with US,
  UK, German and French layouts. It falls back to `ydotool` (which needs
  root once) when the text has a character your first keyboard layout has no
  key for (including dead keys, such as `^` on a German layout), when
  another layout is active, and for `key_down()`/`key_up()`. It also falls
  back while another program's virtual keyboard is Hyprland's main keyboard
  (another running copy of this server from an older version, or a tool like
  `wtype`); pressing a key on your own keyboard ends that. On Sway,
  XWayland typing always uses `ydotool`.
- Linux: `screenshot(region=True)` opens an interactive crosshair on the
  live display: not useful in a fully unattended loop, only when a human
  is at the keyboard to help pick the region.
- Windows: `screenshot(region=True)` isn't implemented at all; it raises
  immediately.
- Windows: `focus_window` may silently fail to raise a window, depending on
  what currently holds focus. This is a Windows OS restriction
  (`SetForegroundWindow` foreground-lock), not a bug in this code, and
  there's no clean workaround.
- Windows: `key()`'s modifier/key names (`ctrl`, `alt`, `Return`, …) are
  translated to `pyautogui` names via a small lookup table in
  `backends/windows.py`; common keys should work, but it hasn't been
  exhaustively checked against every `pyautogui` key name.
- `paste_text()` overwrites whatever is currently on the clipboard, and
  does nothing to restore it afterward.
- `find_elements()` on Linux (AT-SPI) only works for apps that expose an
  accessibility tree in the first place; not every app does. GTK/Qt apps
  generally do. Electron/Chromium apps (VS Code, Chrome, Slack, Discord,
  ...) generally *don't*, unless launched with accessibility
  force-enabled (e.g. `--force-renderer-accessibility` for
  Chromium-based apps), which this project doesn't do for you. When a
  window has no AT-SPI application, `find_elements()` raises a clear
  error naming it rather than returning nothing: that's the target
  app's limitation, not a bug here.
- `find_elements()` on Windows (UI Automation, via the `uiautomation`
  package) is written against its documented API but, like the rest of
  the Windows backend, hasn't been run on a real Windows machine yet.
  Some apps' UIA trees are slow to enumerate; a depth/element cap guards
  against pathologically large trees but hasn't been tuned against a
  real slow app.

## Tests

```bash
uv run pytest
```

Unit tests cover both backends' pure logic (argument building, validation,
fallback behavior, stepping) and server.py's tool-level composition, by
monkeypatching the single subprocess choke point (`linux._run`) or the
relevant `pyautogui`/`pywin32` calls -- they don't touch a real compositor,
`ydotoold`, or Windows API, so they run the same in CI as on either dev
machine. The one exception is a real screenshot test that runs only on
Windows. They're a safety net for the logic in this repo, not a substitute
for the live, on-machine testing described throughout this README and the
CHANGELOG for anything that depends on real OS/compositor behavior.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md).

## License

[MIT](LICENSE)
