# Contributing to claudehands

## Setup

```bash
git clone https://github.com/harry-sandhu/claudehands.git
cd claudehands
uv sync
```

To actually exercise the tools against a live Claude Code session, follow
the install steps in `README.md` (ydotoold setup on Linux, `claude mcp add`)
pointing at your local clone instead of a fresh `git clone`.

## Project layout

```
src/claudehands/
  server.py           # MCP tool definitions; delegates everything to a backend
  backends/
    __init__.py        # picks linux.py or windows.py via platform.system()
    linux.py            # grim/slurp, ydotool, hyprctl
    windows.py           # pyautogui, pywin32
scripts/
  windows_smoke_test.py  # run this on a real Windows machine -- see README
```

Each backend exposes the same plain-function interface (`screenshot`,
`list_windows`, `move_mouse`, `press_combo`, `scroll`, ...). `server.py`
only wires those into MCP tool decorators — it has no OS-specific logic
itself. Adding a capability means adding a function to both backends (or
to one, if it's genuinely platform-only, like Linux's `wlrctl`-vs-fallback
scroll path).

## Before opening a PR

- **Run ShellCheck on `install.sh`** if you touch it:
  `uvx --from shellcheck-py shellcheck install.sh` (no local shellcheck
  install needed). CI runs this too, but catching it locally is faster.
- **Run `uv run ruff check .` and `uv run mypy src`** before pushing
  Python changes — CI runs both too.
- **Test against a real app, not just that the code runs.** A function
  that executes without throwing isn't the same as one that does the
  right thing on screen — `ydotool`/`pyautogui` calls can "succeed"
  while doing nothing or the wrong thing. Launch something (even a plain
  text file in a browser works well for scroll/click/type), take a
  before/after screenshot, and look at it.
- **State what you actually tested, in the PR description.** This repo has
  exactly one actually-verified platform/compositor combo right now: Linux
  under Hyprland. Everything else (other wlroots compositors, Windows) is
  written against documented APIs but unconfirmed in practice — say so
  plainly rather than implying it's been checked. If you *do* get it
  running on Windows or another compositor, that confirmation is one of
  the most valuable things you can contribute — update the README's
  "Known limitations" section to reflect it.
- **Don't paper over a platform gap with a fake implementation.** If a
  capability genuinely isn't achievable on a platform (see: no wheel/scroll
  command in `ydotool`), leave it unregistered or raise `NotImplementedError`
  with a clear message, rather than silently doing something that only
  looks like it worked. `linux.py`'s `scroll()` falling back to Page-Up/
  Page-Down (not a real wheel event, and documented as such) is the
  acceptable version of this pattern; a tool that reports success while
  doing nothing is not.

## Cutting a release

1. Bump `version` in `pyproject.toml`.
2. Turn `CHANGELOG.md`'s top section into `## [x.y.z] - YYYY-MM-DD`.
3. Tag it (`git tag vx.y.z && git push origin vx.y.z`).
4. Update the `curl .../vX.Y.Z/install.sh` tag in README.md's one-command
   install to match — it's pinned to a tag on purpose, so a user doesn't
   get a half-finished `master` mid-development.

## Reporting a bug

Include: OS, compositor (Linux) or Windows version, the exact tool call
and arguments, and what actually happened vs. what you expected. A
screenshot of the before/after state is worth a lot here, since most bugs
in this kind of code look like "the command ran, but the wrong thing (or
nothing) happened on screen."
