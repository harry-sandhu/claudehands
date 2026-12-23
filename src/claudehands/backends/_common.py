"""Logic shared between backends/linux.py and backends/windows.py.

Kept intentionally tiny: the two backends talk to completely different
APIs (ydotool/hyprctl vs. pyautogui/pywin32), so there's little that's
actually common beyond pure math/sequencing like this. A previous review
found the drag() waypoint-stepping formula copy-pasted verbatim in both
files with nothing enforcing they stay in sync -- this is that formula,
extracted once.
"""

from collections.abc import Iterator


def waypoints(x1: int, y1: int, x2: int, y2: int, steps: int) -> Iterator[tuple[int, int]]:
    """Yield `steps` (x, y) points evenly spaced from (x1, y1) to (x2, y2),
    inclusive of the endpoint but not the start (the caller is expected to
    already be at (x1, y1) before iterating this). `steps` is clamped to
    at least 1, so a single call always yields at least the endpoint."""
    steps = max(1, steps)
    for i in range(1, steps + 1):
        yield round(x1 + (x2 - x1) * i / steps), round(y1 + (y2 - y1) * i / steps)
