"""Undo logs for apply, rename and dupes.

Each change is appended to the log as soon as it is made (one JSON object per line),
so even if the run is killed halfway, everything already changed can be undone.
Older backups written as one JSON list are still read.
"""
import json
import os
import shutil
import time


def unique_path(path):
    """`path`, or `name (2).ext`, `name (3).ext`... if it already exists."""
    if not os.path.lexists(path):
        return path
    base, ext = os.path.splitext(path)
    n = 2
    while os.path.lexists(f"{base} ({n}){ext}"):
        n += 1
    return f"{base} ({n}){ext}"


class BackupLog:
    """Append-only log, created on the first entry (a run that changes nothing leaves no file)."""

    def __init__(self, folder, prefix):
        self.path = unique_path(os.path.join(folder, time.strftime(f"{prefix}-%Y%m%d-%H%M%S.jsonl")))
        self.count = 0
        self._fh = None

    def add(self, entry):
        if self._fh is None:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            self._fh = open(self.path, "a", encoding="utf-8")
        self._fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
        self._fh.flush()  # on disk now, in case the run is killed
        self.count += 1

    def close(self):
        if self._fh:
            self._fh.close()
            self._fh = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
        return False


def load(path):
    """Entries of a backup: a JSON list (older versions) or JSON lines (a half-written
    last line, from a run killed mid-write, is ignored)."""
    with open(path, encoding="utf-8") as fh:
        text = fh.read()
    try:
        data = json.loads(text)
        return data if isinstance(data, list) else [data]
    except ValueError:
        pass
    entries = []
    for line in text.splitlines():
        line = line.strip()
        if line:
            try:
                entries.append(json.loads(line))
            except ValueError:
                continue
    return entries


def move(src, dest):
    """Move a file, also across drives, creating the destination folder."""
    os.makedirs(os.path.dirname(dest) or ".", exist_ok=True)
    shutil.move(src, dest)


def undo_moves(entries, log=print):
    """Reverse {"from", "to"} moves (renames and dupes), newest first."""
    n = 0
    for r in reversed(entries):
        src, dest = r["to"], r["from"]
        # On Windows/macOS a case-only rename ("song.mp3" -> "Song.mp3") makes both exist.
        same = os.path.exists(dest) and os.path.exists(src) and os.path.samefile(src, dest)
        if os.path.exists(src) and (not os.path.exists(dest) or same):
            try:
                move(src, dest)
                n += 1
            except OSError as e:
                log(f"  ERROR {src}: {e}")
        else:
            log(f"  skipped {src} (moved or replaced since)")
    log(f"Restored {n} of {len(entries)} files")
    return n


def recent(folder, limit=10):
    """Newest backup files first."""
    try:
        names = [n for n in os.listdir(folder) if n.endswith((".json", ".jsonl"))]
    except OSError:
        return []
    paths = [os.path.join(folder, n) for n in names]
    return sorted(paths, key=os.path.getmtime, reverse=True)[:limit]
