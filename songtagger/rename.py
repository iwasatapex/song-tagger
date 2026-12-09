"""Rename files from their tags, e.g. 'Artist - Title.mp3'."""
import os
import re

from . import backup
from .parse import is_junk, is_messy

DEFAULT_FORMAT = "{artist} - {title}"
WINDOWS_RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)),
                    *(f"LPT{i}" for i in range(1, 10))}


def safe(s):
    """Make text usable as a filename on Linux, Windows and phones."""
    s = s.replace(":", " -").replace("/", "-").replace("\\", "-").replace('"', "'")
    s = re.sub(r'[<>|?*\x00-\x1f]', "", s)
    s = re.sub(r"\s+", " ", s).strip(" .")
    return s


def target_for(path, tags, fmt):
    title, artist = tags["title"], tags["artist"]
    if not title or not artist:
        return None, "no title/artist tag yet"
    if is_messy(title) or is_messy(artist) or is_junk(artist):
        return None, "tags still look messy"
    if re.search(r"\b(feat|ft)\b\.?", artist, re.I):
        # "LMFAO feat. X - Party Rock Anthem (feat. X)": don't say it twice
        title = re.sub(r"\s*[\(\[](feat|ft)\b\.?[^\)\]]*[\)\]]", "", title, flags=re.I) or title
    # all-lowercase tag ("nobodys fault but mine") -> capitalised words in the filename
    title, artist = (re.sub(r"(^|(?<=[\s(\[-]))([a-z])", lambda m: m[1] + m[2].upper(), x)
                     if x == x.lower() else x for x in (title, artist))
    year = (tags["date"] or "")[:4]
    track = (tags["tracknumber"] or "").split("/")[0]
    stem = safe(fmt.format(artist=artist, title=title, album=tags["album"] or "",
                           year=year, track=track.zfill(2) if track else ""))
    stem = re.sub(r"^[\s\-–.]+|[\s\-–.]+$", "", stem)
    if not stem:
        return None, "empty name"
    if stem.split(".")[0].rstrip().upper() in WINDOWS_RESERVED:
        stem += "_"  # "CON.mp3", "NUL.mp3"... can't exist on Windows
    ext = os.path.splitext(path)[1].lower()
    while len((stem + ext).encode()) > 200:  # stay well under filesystem limits
        stem = stem[:-1]
    return os.path.join(os.path.dirname(path), stem.rstrip() + ext), None


FORMAT_FIELDS = {"artist", "title", "album", "year", "track"}


def check_format(fmt):
    """Raise ValueError for a pattern str.format can't fill from FORMAT_FIELDS."""
    import string
    try:
        names = {f for _, f, _, _ in string.Formatter().parse(fmt) if f is not None}
    except ValueError as e:
        raise ValueError(f"bad --format {fmt!r}: {e}") from None
    unknown = names - FORMAT_FIELDS
    if unknown or not names:
        raise ValueError(f"bad --format {fmt!r}: use only "
                         + " ".join("{%s}" % f for f in sorted(FORMAT_FIELDS)))


def run(root, apply=False, fmt=DEFAULT_FORMAT, backup_dir=None, log=print, exclude=(),
        from_plan=None):
    from .cli import find_audio, read_all
    check_format(fmt)
    files, _ = find_audio(root, exclude)
    if from_plan:
        # only the songs whose tags were applied from this plan ('auto' / 'yes' rows)
        from .plancsv import approved, read_plan
        ok = {r["file"] for r in read_plan(from_plan)[1] if approved(r)}
        files = [f for f in files if f in ok]
    renames, skipped, claimed = [], {}, set()
    for p, tags, _, _ in read_all(files):
        if tags is None:
            skipped[p] = "unreadable"
            continue
        dest, why = target_for(p, tags, fmt)
        if not dest:
            skipped[p] = why
            continue
        if dest == p:
            claimed.add(dest.lower())
            continue
        base, ext = os.path.splitext(dest)
        n = 2
        while dest.lower() in claimed or (os.path.exists(dest) and not os.path.samefile(dest, p)):
            dest = f"{base} ({n}){ext}"
            n += 1
        if dest == p:
            continue
        claimed.add(dest.lower())
        renames.append({"from": p, "to": dest})

    for r in renames:
        log(f"{os.path.relpath(r['from'], root)}\n    -> {os.path.basename(r['to'])}")
    reasons = {}
    for why in skipped.values():
        reasons[why] = reasons.get(why, 0) + 1
    log(f"\n{len(renames)} files to rename; {len(skipped)} left as they are "
        + ", ".join(f"({v} {k})" for k, v in reasons.items()))

    if apply and renames:
        done = []
        try:
            with backup.BackupLog(backup_dir, "renames") as blog:
                for r in renames:
                    if os.path.exists(r["to"]) and not os.path.samefile(r["to"], r["from"]):
                        log(f"  skipped {r['from']}: {r['to']} appeared meanwhile")
                        continue
                    try:
                        os.rename(r["from"], r["to"])
                    except OSError as e:
                        log(f"  ERROR {r['from']}: {e}")
                        continue
                    blog.add(r)
                    done.append(r)
        finally:
            if from_plan and done:  # keep the plan pointing at the files, even if interrupted
                _repoint_plan(from_plan, {r["from"]: r["to"] for r in done})
        if done:
            log(f"Renamed {len(done)} files. Undo with:\n  song-tagger undo \"{blog.path}\"")
        else:
            log("No files were renamed.")
    elif renames:
        log("Preview only. Run again with --apply to rename.")
    return len(renames)


def undo(entries, log=print):
    return backup.undo_moves(entries, log)


def _repoint_plan(plan, mapping):
    from .plancsv import read_plan, write_plan
    cols, rows = read_plan(plan)
    for r in rows:
        r["file"] = mapping.get(r["file"], r["file"])
    write_plan(plan, cols, rows)
