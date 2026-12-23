# Changelog

All notable changes to this project are documented in this file.

## [Unreleased]

### Fixed
- Found via a 20-agent parallel code review:
  - Linux: `drag()` no longer leaves the virtual mouse button held down
    if an intermediate `move_mouse()` call raises (e.g. a transient
    hyprctl/ydotool failure) — the release now happens in a `finally`.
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

### Added
- Gap-filling tools identified by an 8-agent necessity/gap audit, on both
  backends unless noted:
  - `minimize_window`, `maximize_window`, `restore_window` — first-class
    window-state tools (previously only buildable on Linux by combining
    `switch_workspace`/`set_window_workspace`, and missing entirely on
    Windows). Verified live on Linux: minimizing moves the window to
    `special:minimized` and restoring brings it back to its original
    workspace.
  - `key_down(combo)` / `key_up(combo)` — hold a key/combo without an
    immediate release, instead of only the atomic press-release `key()`
    allowed.
  - `get_mouse_position()` — read back the cursor's current coordinates.
  - `get_clipboard()` — read clipboard text (previously write-only via
    `paste_text`).
  - `wait(seconds)` — pause between chained tool calls.
  - `find_window(title_contains, class_contains)` / `wait_for_window(...)`
    — filter/poll for a window by title or class substring, instead of
    parsing `list_windows()` JSON by hand every time.
  - `screenshot(window=...)` — capture just one window instead of the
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
