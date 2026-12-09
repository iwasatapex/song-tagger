"""Where song-tagger keeps its files, the default iTunes country, and console setup.

Everything is per user and works the same whether the package is installed from the
source folder (`pip install -e .`) or as a normal package.
"""
import locale
import os
import re
import shutil
import subprocess
import sys

APP = "song-tagger"
# The source folder; only used to find a cache left there by older versions.
_SOURCE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _app_dir(kind):
    """Per-user folder for "cache" (safe to delete) or "data" (backups)."""
    if os.environ.get("SONG_TAGGER_HOME"):
        return os.path.join(os.path.expanduser(os.environ["SONG_TAGGER_HOME"]), kind)
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser(r"~\AppData\Local")
        return os.path.join(base, APP, kind)
    if sys.platform == "darwin":
        sub = "Caches" if kind == "cache" else "Application Support"
        return os.path.join(os.path.expanduser("~/Library"), sub, APP)
    if kind == "cache":
        base = os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache")
    else:
        base = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
    return os.path.join(base, APP)


def cache_file():
    """Path of the lookup cache. Copies a cache from an older version's location once."""
    path = os.path.join(_app_dir("cache"), "http.json")
    legacy = os.path.join(_SOURCE_DIR, ".cache", "http.json")
    if not os.path.exists(path) and os.path.isfile(legacy):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        shutil.copy2(legacy, path)
        print(f"Copied the lookup cache to {path}\n"
              f"(the old copy in {os.path.dirname(legacy)} can be deleted)", file=sys.stderr)
    return path


def backup_dir():
    """Folder for the backups that `undo` reads."""
    return os.path.join(_app_dir("data"), "backups")


# ---------------- country ----------------

_REGION = re.compile(r"^[A-Za-z]{2,3}[_-]([A-Za-z]{2})(?![A-Za-z])")


def _region(name):
    m = _REGION.match(name or "")
    return m[1].upper() if m else None


def default_country():
    """Two-letter iTunes store code for this user: SONG_TAGGER_COUNTRY, else the
    system region (e.g. en_IN -> IN, en-GB -> GB), else US."""
    if os.environ.get("SONG_TAGGER_COUNTRY"):
        return os.environ["SONG_TAGGER_COUNTRY"].strip().upper()
    for var in ("LC_ALL", "LC_MESSAGES", "LANG"):
        if r := _region(os.environ.get(var)):
            return r
    if sys.platform == "win32":
        try:
            import ctypes
            buf = ctypes.create_unicode_buffer(85)
            if ctypes.windll.kernel32.GetUserDefaultLocaleName(buf, 85) and (r := _region(buf.value)):
                return r
        except Exception:
            pass
    if sys.platform == "darwin":
        try:
            out = subprocess.run(["defaults", "read", "-g", "AppleLocale"],
                                 capture_output=True, text=True, timeout=5).stdout
            if r := _region(out.strip()):
                return r
        except Exception:
            pass
    try:
        if r := _region(locale.getlocale()[0]):
            return r
    except ValueError:
        pass
    return "US"


# ---------------- console ----------------

def safe_console():
    """Never crash on a song title the console can't show (e.g. Hindi or Japanese
    printed to a Windows console or a redirected log): show a replacement mark instead."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")
        except (AttributeError, ValueError):
            pass
