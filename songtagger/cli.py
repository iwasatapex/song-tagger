"""song-tagger: fill in missing song metadata.

  scan   show which tags are missing across the library
  plan   look every incomplete song up online and write a reviewable CSV
  apply  write the CSV's approved rows into the files (only empty fields)
  undo   revert an apply using its backup file
"""
import argparse
import collections
import json
import os
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor

import requests

from . import config
from . import tags as T
from .plancsv import approved, fix_spreadsheet_value, read_plan, write_plan
from .lookup import Http, acoustid_lookup, best_itunes
from .parse import tidy_title, build_hints, coverage, is_junk, is_messy, sim, token_f1

CORE = ["title", "artist", "album", "date", "genre", "tracknumber"]
COLS = ["action", "confidence", "source", "file", "matched", *T.FIELDS, "cover_url", "replacing"]


def find_audio(root, exclude=()):
    """Audio files under root. `exclude`: folder names (or paths relative to root) to skip."""
    skipped = []
    files = []
    excl = {e.strip("/").lower() for e in exclude}
    for d, dirs, fs in os.walk(root):
        rel = os.path.relpath(d, root)
        dirs[:] = sorted(x for x in dirs if not x.startswith(".")
                         and x.lower() not in excl
                         and os.path.normpath(os.path.join(rel, x)).lower() not in excl)
        for f in sorted(fs):
            ext = os.path.splitext(f)[1].lower()
            if ext in T.AUDIO_EXT:
                files.append(os.path.join(d, f))
            elif ext in (".webm", ".wma", ".wav"):
                skipped.append(os.path.join(d, f))
    return files, skipped


def read_all(files):
    def one(p):
        try:
            return p, *T.read(p)
        except Exception as e:  # corrupt / unreadable file
            return p, None, False, str(e)
    with ThreadPoolExecutor(8) as ex:
        return list(ex.map(one, files))


# ---------------- scan ----------------

def cmd_scan(a):
    files, skipped = find_audio(a.root, a.exclude)
    rows = read_all(files)
    bad = [r for r in rows if r[1] is None]
    ok = [r for r in rows if r[1] is not None]
    print(f"{len(files)} audio files under {a.root}")
    for k in T.FIELDS:
        print(f"  missing {k:12} {sum(not t[k] for _, t, _, _ in ok):5}")
    print(f"  missing {'cover art':12} {sum(not c for _, _, c, _ in ok):5}")
    inc = collections.Counter(os.path.relpath(p, a.root).split(os.sep)[0]
                              for p, t, c, _ in ok if any(not t[k] for k in CORE))
    print("\nIncomplete files per top folder:")
    for k, v in inc.most_common():
        print(f"  {v:5}  {k}")
    if bad:
        print(f"\n{len(bad)} unreadable files, e.g. {bad[0][0]}: {bad[0][3]}")
    if skipped:
        print(f"\n{len(skipped)} files in formats that can't hold tags here (e.g. .webm) are skipped")


# ---------------- plan ----------------

def junk_fields(tags):
    """Fields whose current value is a download-site stamp / YouTube title, not information."""
    bad = {k for k in T.FIELDS if tags[k] and is_junk(tags[k])}
    bad |= {k for k in ("title", "artist", "album") if is_messy(tags[k])}
    if "album" in bad:  # track number etc. belonged to the junk album
        bad |= {k for k in ("albumartist", "tracknumber") if tags[k]}
    if is_messy(tags["title"]):
        # YouTube-style rip: date is the upload year, albumartist the channel, genre "Music"
        bad |= {k for k in ("date", "albumartist", "genre") if tags[k]}
    return bad


def decide(path, root, tags, has_cover, dur, http, a):
    hints = build_hints(path, root, tags)
    bad = set() if a.keep_junk else junk_fields(tags)
    eff = {k: ("" if k in bad else v) for k, v in tags.items()}

    fp = None
    if a.acoustid_key and not (eff["title"] and hints.artist_known):
        try:
            fp = acoustid_lookup(http, path, a.acoustid_key)
        except FileNotFoundError:
            print("    fpcalc (chromaprint) is not installed: fingerprinting off for this run",
                  file=sys.stderr)
            a.acoustid_key = ""
        except Exception as e:
            print(f"    acoustid failed: {e}", file=sys.stderr)
            if "API key" in str(e):
                print("    -> turning fingerprinting off for this run; check your key", file=sys.stderr)
                a.acoustid_key = ""
        if fp:
            hints.title, hints.artist, hints.artist_known = fp["title"], fp["artist"], True
            hints.context += f' {fp["title"]} {fp["artist"]}'
            hints.queries = [f'{fp["artist"]} {fp["title"]}', fp["title"]]

    it, it_s = best_itunes(http, hints, dur, a.country)
    it_ok = it is not None and it_s >= a.threshold

    if fp:
        conf, ident = fp["score"], fp
        album_src = it if it_ok else fp
        genre_src = it if it_ok else None
        source = "acoustid+itunes" if it_ok else "acoustid"
    elif it:
        conf, ident, album_src, genre_src, source = it_s, it, it, it, "itunes"
    else:
        conf, ident, album_src, genre_src, source = 0.0, None, None, None, "none"

    # A YouTube-style file usually has the uploading channel as "artist".
    # Also "melodymansdream" as artist with "Nick Lucas - Tip Toe..." as title.
    if (ident and eff["artist"] and not a.keep_junk
            and (is_messy(tags["title"]) or coverage(ident["artist"], tags["title"]) >= 0.99)
            and token_f1(eff["artist"], ident["artist"]) == 0
            and coverage(ident["artist"], eff["artist"]) == 0):
        bad.add("artist")
        eff["artist"] = ""
    # Title tag "Nick Lucas - Tip Toe Thru The Tulips": artist baked into the title
    if (ident and eff["title"] and not a.keep_junk and re.search(r"\s[-–]\s", tags["title"])
            and coverage(ident["artist"], tags["title"]) >= 0.99
            and not re.search(r"\s[-–]\s", ident["title"])):
        bad.add("title")
        eff["title"] = ""

    vals = {}
    if ident:
        for k in ("title", "artist"):
            if not eff[k]:
                vals[k] = tidy_title(ident[k]) if k == "title" else ident[k]
        if not eff["album"]:
            for k in ("album", "albumartist", "tracknumber"):
                if not eff[k]:
                    vals[k] = album_src[k]
        elif sim(eff["album"], album_src["album"]) >= 0.85:
            for k in ("albumartist", "tracknumber"):
                if not eff[k]:
                    vals[k] = album_src[k]
        if not eff["date"]:
            # Not the folder year: "Year Wise/2024" turned out to mean the download year.
            vals["date"] = str((fp and fp["date"]) or album_src.get("orig_year")
                               or album_src["date"] or "")
        if not eff["genre"] and genre_src:
            vals["genre"] = genre_src["genre"]
    else:
        # Nothing found online: fall back to what the filename / folders say.
        if not eff["title"] and hints.title:
            vals["title"] = hints.title
            if not eff["artist"] and hints.artist:
                vals["artist"] = hints.artist
            conf, source = 0.5, "filename"

    vals = {k: v for k, v in vals.items() if v}
    cover_url = ""
    if not has_cover and not a.no_cover and ident:
        cover_url = (it["cover_url"] if (it_ok or not fp) and it else fp["cover_url"]) or ""

    if not vals and not cover_url:
        action = "nomatch" if not ident else "nothing"
    else:
        action = "auto" if conf >= a.threshold else "review"
    matched = (f'{ident["artist"]} - {ident["title"]}'
               + (f' [{album_src["album"]}]' if album_src and album_src["album"] else "")
               ) if ident else ""
    replacing = {k: tags[k] for k in vals if tags[k]}
    row = {"action": action, "confidence": f"{conf:.2f}", "source": source,
           "file": path, "matched": matched, "cover_url": cover_url,
           "replacing": json.dumps(replacing, ensure_ascii=False) if replacing else ""}
    row.update({k: vals.get(k, "") for k in T.FIELDS})
    return row


def cmd_plan(a):
    files, _ = find_audio(a.root, a.exclude)
    if a.only:
        files = [f for f in files if a.only.lower() in f.lower()]
    prev = None
    if a.redo:
        # look up again only what is still unresolved in an existing plan
        _, prev = read_plan(a.redo)
        again = {r["file"]: r["action"].strip().lower() for r in prev
                 if r["action"].strip().lower() in ("review", "nomatch", "error", "no")}
        files = [f for f in files if f in again]
    todo = []
    for p, t, c, d in read_all(files):
        if t is None:
            continue
        if any(not t[k] for k in CORE) or (not c and not a.no_cover):
            todo.append((p, t, c, d))
    if a.limit:
        todo = todo[: a.limit]
    print(f"{len(todo)} files need something. Looking them up "
          f"({'fingerprint + ' if a.acoustid_key else ''}iTunes, ~3s each, cached)...")

    http = Http(config.cache_file(),
                {"itunes": a.itunes_interval, "acoustid": 0.34})
    rows = []
    try:
        for i, (p, t, c, d) in enumerate(todo, 1):
            try:
                row = decide(p, a.root, t, c, d, http, a)
            except requests.HTTPError as e:
                resp = e.response
                if resp is not None and resp.status_code == 400 and "itunes.apple.com" in resp.url:
                    print(f"iTunes rejected the search. Is --country {a.country} a real store "
                          "code (US, GB, IN, DE...)? Stopping.", file=sys.stderr)
                    break
                row = {"action": "error", "confidence": "0", "source": str(e)[:80], "file": p}
            except Exception as e:
                row = {"action": "error", "confidence": "0", "source": str(e)[:80], "file": p}
            rows.append(row)
            print(f"[{i}/{len(todo)}] {row['action']:7} {row['confidence']:>4}  "
                  f"{os.path.relpath(p, a.root)}  ->  {row.get('matched', '')}", flush=True)
    except KeyboardInterrupt:
        print("\ninterrupted: writing what we have so far")
    finally:
        http.flush()

    if prev is not None:
        for r in rows:  # you said no to the old match: never auto-apply a new one
            if again.get(r["file"]) == "no" and r["action"] == "auto":
                r["action"] = "review"
        new = {r["file"]: r for r in rows}
        rows = [new.get(r["file"], r) for r in prev]
        a.out = a.out or a.redo
    a.out = a.out or "plan.csv"
    order = {"auto": 0, "yes": 0, "review": 1, "nomatch": 2, "error": 3, "nothing": 4}
    rows.sort(key=lambda r: (order.get(r["action"], 9), r["file"]))
    write_plan(a.out, COLS, rows)
    cnt = collections.Counter(r["action"] for r in rows)
    print(f"\nWrote {a.out}: " + ", ".join(f"{v} {k}" for k, v in cnt.most_common()))
    print("Open it in a spreadsheet. Rows marked 'auto' will be applied; change 'review' to 'yes'\n"
          "for rows you approve. The 'replacing' column shows junk values that will be overwritten.\n"
          "Fix any value you like, or change a row to 'no'. Then run:\n"
          f"  song-tagger apply {a.out}")


# ---------------- apply / undo ----------------

def cmd_apply(a):
    rows = [r for r in read_plan(a.plan)[1] if approved(r)]
    bdir = config.backup_dir()
    os.makedirs(bdir, exist_ok=True)
    bpath = os.path.join(bdir, time.strftime("backup-%Y%m%d-%H%M%S.json"))
    http = Http(config.cache_file(), {})
    covers, log, n_err = {}, [], 0
    print(f"{'Dry run: would apply' if a.dry_run else 'Applying'} {len(rows)} rows")
    try:
        for r in rows:
            p = r["file"]
            try:
                cur, has_cover, _ = T.read(p)
                old = json.loads(r.get("replacing") or "{}")
                vals = {}
                for k in T.FIELDS:
                    v = (r.get(k) or "").strip()
                    if not v:
                        continue
                    fixed = fix_spreadsheet_value(k, v)
                    if fixed is None:
                        print(f"  skipping {k} {v!r} for {p}: not a valid {k} "
                              "(a spreadsheet may have reformatted it)")
                        continue
                    if fixed != cur[k] and (not cur[k] or (k in old and cur[k] == old[k])):
                        vals[k] = fixed
                before = {k: cur[k] for k in vals if cur[k]}
                cover = None
                url = r.get("cover_url", "").strip()
                if url and not has_cover and a.dry_run:
                    cover = b"(cover)"  # previewing: no need to download it
                elif url and not has_cover:
                    if url not in covers:
                        try:
                            covers[url] = http.get_bytes(url)
                        except Exception as e:
                            print(f"  cover download failed for {p}: {e}")
                            covers[url] = None
                    cover = covers[url]
                if not vals and not cover:
                    continue
                if a.dry_run:
                    print(f"  {p}: {vals}{' + cover' if cover else ''}")
                    continue
                T.write(p, vals, cover)
                log.append({"file": p, "added": vals, "before": before,
                            "cover_added": bool(cover)})
            except Exception as e:
                n_err += 1
                print(f"  ERROR {p}: {e}")
    finally:
        if log:
            with open(bpath, "w", encoding="utf-8") as fh:
                json.dump(log, fh, indent=1, ensure_ascii=False)
    if not a.dry_run:
        print(f"Updated {len(log)} files ({n_err} errors). Undo with:\n  song-tagger undo {bpath}")


def cmd_undo(a):
    with open(a.backup, encoding="utf-8") as fh:
        log = json.load(fh)
    if log and "to" in log[0]:  # a rename log
        from .rename import undo
        undo(log)
        return
    for e in log:
        try:
            T.undo(e["file"], e["added"], e.get("before", {}), e["cover_added"])
        except Exception as ex:
            print(f"  ERROR {e['file']}: {ex}")
    print(f"Reverted {len(log)} files")


def cmd_dupes(a):
    from .dupes import run
    run(a.root, a.move_to, extra=a.also or [], exclude=a.exclude)


def cmd_rename(a):
    from .rename import run
    run(a.root, apply=a.apply, fmt=a.format, backup_dir=config.backup_dir(),
        exclude=a.exclude, from_plan=a.from_plan)


def main(argv=None):
    config.safe_console()
    ap = argparse.ArgumentParser(prog="song-tagger", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    default_root = os.path.expanduser("~/Music")

    s = sub.add_parser("scan", help="report missing tags")
    s.add_argument("root", nargs="?", default=default_root)
    s.add_argument("-x", "--exclude", action="append", default=[], metavar="FOLDER",
                   help='skip this folder (repeatable), e.g. -x "Hindi Songs"')
    s.set_defaults(fn=cmd_scan)

    s = sub.add_parser("plan", help="look up missing info, write a CSV to review")
    s.add_argument("root", nargs="?", default=default_root)
    s.add_argument("-x", "--exclude", action="append", default=[], metavar="FOLDER",
                   help='skip this folder (repeatable), e.g. -x "Hindi Songs"')
    s.add_argument("-o", "--out", help="CSV to write (default plan.csv; with --redo, that plan)")
    s.add_argument("--acoustid-key", default=os.environ.get("ACOUSTID_API_KEY", ""),
                   help="free key from https://acoustid.org/new-application (or env ACOUSTID_API_KEY)")
    s.add_argument("--country", type=str.upper, default=config.default_country(),
                   help="two-letter iTunes store country (default: from your system region, "
                        "now %(default)s; or set SONG_TAGGER_COUNTRY)")
    s.add_argument("--threshold", type=float, default=0.8, help="confidence for 'auto' rows")
    s.add_argument("--no-cover", action="store_true", help="don't add cover art")
    s.add_argument("--keep-junk", action="store_true",
                   help="never replace existing values, even site stamps like 'www.SongsLover.pk'")
    s.add_argument("--only", help="only files whose path contains this text")
    s.add_argument("--redo", metavar="PLAN_CSV",
                   help="look up again only the review/nomatch/no rows of this plan and "
                        "update them in place (keeps your decisions on the others)")
    s.add_argument("--limit", type=int, help="only the first N files (for a test run)")
    s.add_argument("--itunes-interval", type=float, default=3.1,
                   help="seconds between iTunes calls (Apple allows ~20/min)")
    s.set_defaults(fn=cmd_plan)

    s = sub.add_parser("apply", help="write approved rows of a plan into the files")
    s.add_argument("plan")
    s.add_argument("-n", "--dry-run", action="store_true")
    s.set_defaults(fn=cmd_apply)

    s = sub.add_parser("dupes", help="find the same recording stored twice (by audio fingerprint)")
    s.add_argument("root", nargs="?", default=default_root)
    s.add_argument("-x", "--exclude", action="append", default=[], metavar="FOLDER",
                   help='skip this folder (repeatable), e.g. -x "Hindi Songs"')
    s.add_argument("--move-to", help="move the extra copies here (default: only list them)")
    s.add_argument("--also", nargs="*", help="extra files outside the library to compare too")
    s.set_defaults(fn=cmd_dupes)

    s = sub.add_parser("rename", help="rename files from their tags (preview unless --apply)")
    s.add_argument("root", nargs="?", default=default_root)
    s.add_argument("-x", "--exclude", action="append", default=[], metavar="FOLDER",
                   help='skip this folder (repeatable), e.g. -x "Hindi Songs"')
    s.add_argument("--apply", action="store_true", help="actually rename")
    s.add_argument("--from-plan", metavar="PLAN_CSV",
                   help="only rename songs approved in this plan (auto/yes rows)")
    s.add_argument("--format", default="{artist} - {title}",
                   help="name pattern; fields: {artist} {title} {album} {year} {track}")
    s.set_defaults(fn=cmd_rename)

    s = sub.add_parser("undo", help="revert an apply or a rename")
    s.add_argument("backup")
    s.set_defaults(fn=cmd_undo)

    a = ap.parse_args(argv)
    if getattr(a, "root", None):
        a.root = os.path.abspath(os.path.expanduser(a.root))
        if not os.path.isdir(a.root):
            ap.error(f"music folder not found: {a.root}")
    if a.cmd == "plan" and not re.fullmatch(r"[A-Z]{2}", a.country):
        ap.error(f"--country must be a two-letter code like US, GB or IN, not {a.country!r}")
    if a.cmd == "rename":
        from .rename import check_format
        try:
            check_format(a.format)
        except ValueError as e:
            ap.error(str(e))
    a.fn(a)


if __name__ == "__main__":
    main()
