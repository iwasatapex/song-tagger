"""Reading and writing tags in a format-independent way (mp3, m4a, flac, opus, ogg)."""
import base64

import mutagen
from mutagen.flac import FLAC, Picture
from mutagen.id3 import APIC, ID3
from mutagen.mp3 import MP3
from mutagen.mp4 import MP4, MP4Cover

FIELDS = ["title", "artist", "album", "albumartist", "date", "genre", "tracknumber"]
AUDIO_EXT = {".mp3", ".m4a", ".flac", ".opus", ".ogg"}


def _first(tags, key):
    if tags is None:
        return ""
    try:
        val = tags.get(key)
    except (KeyError, ValueError):
        return ""
    if not val:
        return ""
    return str(val[0]).strip()


def read(path):
    """Return ({field: value or ''}, has_cover, duration_seconds)."""
    f = mutagen.File(path, easy=True)
    if f is None:
        raise ValueError("unsupported file")
    values = {k: _first(f.tags, k) for k in FIELDS}
    return values, has_cover(path), float(getattr(f.info, "length", 0) or 0)


def has_cover(path):
    f = mutagen.File(path)
    if f is None or f.tags is None:
        return bool(isinstance(f, FLAC) and f.pictures)
    if isinstance(f, MP3):
        return any(k.startswith("APIC") for k in f.tags.keys())
    if isinstance(f, MP4):
        return "covr" in f.tags
    if isinstance(f, FLAC):
        return bool(f.pictures)
    return "metadata_block_picture" in f.tags or "coverart" in f.tags  # ogg/opus


def _id3_version(path):
    try:
        return 4 if ID3(path).version[1] == 4 else 3
    except Exception:
        return 3  # no tag yet: v2.3 is the most widely readable


def write(path, values, cover=None):
    """Set the given fields (only those passed) and optionally embed cover bytes."""
    is_mp3 = isinstance(mutagen.File(path), MP3)  # by content, not extension
    v2 = _id3_version(path) if is_mp3 else None
    if values:
        f = mutagen.File(path, easy=True)
        if f.tags is None:
            f.add_tags()
        for k, v in values.items():
            f[k] = [v]
        f.save(v2_version=v2) if is_mp3 else f.save()
    if cover:
        _add_cover(path, cover, v2)


def is_image(data):
    """True for JPEG or PNG bytes (not, say, an HTML error page)."""
    return bool(data) and (data[:3] == b"\xff\xd8\xff" or data[:8] == b"\x89PNG\r\n\x1a\n")


def _mime(data):
    return "image/png" if data[:8] == b"\x89PNG\r\n\x1a\n" else "image/jpeg"


def _add_cover(path, data, v2):
    f = mutagen.File(path)
    mime = _mime(data)
    if isinstance(f, MP3):
        if f.tags is None:
            f.add_tags()
        f.tags.add(APIC(encoding=3, mime=mime, type=3, desc="Cover", data=data))
        f.save(v2_version=v2)
    elif isinstance(f, MP4):
        if f.tags is None:
            f.add_tags()
        fmt = MP4Cover.FORMAT_PNG if mime == "image/png" else MP4Cover.FORMAT_JPEG
        f.tags["covr"] = [MP4Cover(data, imageformat=fmt)]
        f.save()
    else:
        pic = Picture()
        pic.type, pic.mime, pic.desc, pic.data = 3, mime, "Cover", data
        if isinstance(f, FLAC):
            f.add_picture(pic)
        else:
            f.tags["metadata_block_picture"] = [base64.b64encode(pic.write()).decode("ascii")]
        f.save()


def undo(path, added, before, cover_added):
    """Put back the values we replaced / remove those we added (if still unchanged)."""
    is_mp3 = isinstance(mutagen.File(path), MP3)  # by content, not extension
    v2 = _id3_version(path) if is_mp3 else None
    if added:
        f = mutagen.File(path, easy=True)
        if f.tags is None:
            return  # tags were stripped since: nothing of ours left to undo
        for k, v in added.items():
            if _first(f.tags, k) != v:
                continue  # changed since: leave it alone
            if before.get(k):
                f[k] = [before[k]]
            else:
                del f[k]
        f.save(v2_version=v2) if is_mp3 else f.save()
    if cover_added:
        f = mutagen.File(path)
        if isinstance(f, MP3):
            f.tags.delall("APIC")
            f.save(v2_version=v2)
        elif isinstance(f, MP4):
            f.tags.pop("covr", None)
            f.save()
        elif isinstance(f, FLAC):
            f.clear_pictures()
            f.save()
        elif f.tags is not None and "metadata_block_picture" in f.tags:
            del f.tags["metadata_block_picture"]  # VComment.pop() takes no default
            f.save()
