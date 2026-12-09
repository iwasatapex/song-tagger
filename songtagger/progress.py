"""A one-line progress bar for long jobs, e.g.

    Looking up  [██████████████████░░]  90%  540/600  ~1m 30s left  Dream On.mp3

Drawn only when the output is a terminal; in a log file or pipe it stays silent and
the normal per-file lines are printed as before. Uses only a carriage return (no
terminal escape codes), so it also works in the plain Windows console.
"""
import os
import shutil
import sys
import time
import unicodedata

_active = None  # the bar being drawn, so messages can be printed above it


def echo(msg="", err=False):
    """print() that doesn't collide with a progress bar on screen."""
    stream = sys.stderr if err else sys.stdout
    bar = _active
    if bar and bar.enabled:
        bar._clear()
        print(msg, file=stream, flush=True)
        bar._draw(force=True)
    else:
        print(msg, file=stream, flush=True)


def _cols(ch):
    """Terminal columns a character takes: 0 for combining marks, 2 for CJK."""
    if unicodedata.combining(ch) or unicodedata.category(ch) in ("Mn", "Me", "Cf"):
        return 0
    return 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1


def width_of(s):
    return sum(_cols(c) for c in s)


def fit(s, width, tail="…"):
    """Cut s to at most `width` terminal columns, ending in `tail` if cut."""
    if width_of(s) <= width:
        return s
    room, out, used = width - width_of(tail), [], 0
    for c in s:
        w = _cols(c)
        if used + w > room:
            break
        out.append(c)
        used += w
    return "".join(out) + tail


def _duration(sec):
    sec = int(sec)
    if sec < 60:
        return f"{sec}s"
    if sec < 3600:
        return f"{sec // 60}m {sec % 60:02d}s"
    return f"{sec // 3600}h {sec % 3600 // 60:02d}m"


class Progress:
    def __init__(self, total, label="", stream=None, enabled=None):
        self.total = max(0, int(total))
        self.label = label
        self.stream = stream or sys.stdout
        if enabled is None:
            enabled = (self.total > 0 and hasattr(self.stream, "isatty") and self.stream.isatty()
                       and os.environ.get("TERM") != "dumb")
        self.enabled = enabled
        enc = (getattr(self.stream, "encoding", "") or "").lower().replace("-", "")
        utf = enc.startswith("utf")
        self.fill, self.empty, self.tail = ("█", "░", "…") if utf else ("#", "-", "...")
        self.done = 0
        self.note = ""
        self.start = time.monotonic()
        self._last_draw = 0.0
        self._drawn = 0  # characters currently on the bar line

    # -- use as `with Progress(n, "Reading") as bar:` --
    def __enter__(self):
        global _active
        self._prev, _active = _active, self
        self._draw(force=True)
        return self

    def __exit__(self, *exc):
        global _active
        self.close()
        _active = self._prev
        return False

    def update(self, n=1, note=None):
        self.done = min(self.total, self.done + n)
        if note is not None:
            self.note = note
        self._draw(force=self.done == self.total)

    def track(self, items, note=None):
        """Iterate items, counting each one as done when the loop body finishes
        (including via `continue`). `note(item)` names what is being worked on."""
        for item in items:
            if note:
                self.current(note(item))
            yield item
            self.update()

    def current(self, note):
        """Show what is being worked on right now (e.g. the file being looked up)."""
        self.note = note
        self._draw(force=True)

    def write(self, msg):
        echo(msg)

    def close(self):
        if self.enabled and self._drawn:
            self._draw(force=True)
            self.stream.write("\n")
            self.stream.flush()
            self._drawn = 0
        self.enabled = False

    # -- drawing --
    def line(self, width):
        pct = self.done / self.total if self.total else 1.0
        elapsed = time.monotonic() - self.start
        if 0 < self.done < self.total and elapsed > 1:
            eta = f"  ~{_duration(elapsed / self.done * (self.total - self.done))} left"
        elif self.done == self.total and self.total:
            eta = f"  done in {_duration(elapsed)}"
        else:
            eta = ""
        stats = f"{pct:4.0%}  {self.done}/{self.total}{eta}"
        head = f"{self.label}  " if self.label else ""
        bar_w = max(10, min(30, width - len(head) - len(stats) - 6))
        filled = int(bar_w * pct)
        text = f"{head}[{self.fill * filled}{self.empty * (bar_w - filled)}]  {stats}"
        if self.note and width_of(text) + 6 < width:
            text += "  " + fit(self.note, width - width_of(text) - 2, self.tail)
        return fit(text, width, "")

    def _draw(self, force=False):
        if not self.enabled:
            return
        now = time.monotonic()
        if not force and now - self._last_draw < 0.1:
            return  # redrawing more than 10x a second only slows things down
        self._last_draw = now
        width = shutil.get_terminal_size((80, 24)).columns - 1
        text = self.line(width)
        shown = width_of(text)
        pad = " " * max(0, self._drawn - shown)
        try:
            self.stream.write("\r" + text + pad)
            self.stream.flush()
        except (OSError, ValueError):
            self.enabled = False
            return
        self._drawn = shown

    def _clear(self):
        if self._drawn:
            self.stream.write("\r" + " " * self._drawn + "\r")
            self.stream.flush()
            self._drawn = 0
