"""Find the same recording stored more than once, by comparing audio fingerprints."""
import json
import os
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor

import numpy as np

from . import tags as T
from .progress import Progress

CORE = ["title", "artist", "album", "date", "genre", "tracknumber"]


def raw_fingerprint(path):
    try:
        out = subprocess.run(["fpcalc", "-raw", "-json", "-length", "120", path],
                             capture_output=True, text=True, timeout=180)
        if out.returncode != 0:
            return None
        j = json.loads(out.stdout)
        return float(j["duration"]), np.array(j["fingerprint"], dtype=np.uint32)
    except FileNotFoundError:
        raise
    except (subprocess.TimeoutExpired, ValueError, KeyError):
        return None  # one bad file must not stop the whole run


def similarity(a, b, max_shift=60):
    """Best fraction of identical fingerprint bits over small time shifts (1.0 = same audio)."""
    best = 0.0
    for shift in range(-max_shift, max_shift + 1):
        x, y = (a[shift:], b) if shift >= 0 else (a, b[-shift:])
        n = min(len(x), len(y))
        if n < 50:
            continue
        diff = np.bitwise_count(x[:n] ^ y[:n]).sum()
        best = max(best, 1 - diff / (32 * n))
    return best


def info(path):
    try:
        tags, cover, _ = T.read(path)
        filled = sum(bool(tags[k]) for k in CORE)
    except Exception:
        filled, cover = 0, False
    try:
        probe = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=bit_rate",
                                "-of", "csv=p=0", path],
                               capture_output=True, text=True, timeout=60).stdout
        br = int(probe.strip()) // 1000
    except (OSError, subprocess.TimeoutExpired, ValueError):
        br = 0  # ffprobe missing or unreadable file: rank on tags alone
    return {"bitrate": br, "filled": filled, "cover": cover}


def keep_rank(path, i):
    # Lossless first, then bitrate (in 32 kbps steps, so tiny differences don't matter),
    # then the most complete tags, then the shorter (usually cleaner) filename.
    lossless = path.lower().endswith(".flac")
    return (lossless, i["bitrate"] // 32, i["filled"], i["cover"], -len(os.path.basename(path)))


def find_groups(files, threshold=0.85, duration_window=10, progress=print):
    fps = []
    with (ThreadPoolExecutor(os.cpu_count() or 4) as ex,
          Progress(len(files), "Fingerprinting") as bar):
        for p, r in ex.map(lambda p: (p, raw_fingerprint(p)), files):
            fps.append((p, r))
            bar.update(note=os.path.basename(p))
    fps = [(p, d, fp) for p, r in fps if r for d, fp in [r]]
    fps.sort(key=lambda x: x[1])
    progress(f"fingerprinted {len(fps)} files, comparing...")

    parent = list(range(len(fps)))

    def root(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    with Progress(len(fps), "Comparing") as bar:
        for i, (_, di, fi) in enumerate(bar.track(fps)):
            for j in range(i + 1, len(fps)):
                if fps[j][1] - di > duration_window:
                    break
                if similarity(fi, fps[j][2]) >= threshold:
                    parent[root(j)] = root(i)

    # Same artist + title in the tags: compare whatever the length (a music video
    # has an intro), allowing a shift of about a minute and a slightly lower bar.
    from .parse import VERSION_RE, norm

    def versions(p, title):
        return {m[1].lower() for m in VERSION_RE.finditer(f"{os.path.basename(p)} {title}")}

    by_name, ver = {}, {}
    with Progress(len(fps), "Matching tags") as bar:
        for i, (p, _, _) in enumerate(bar.track(fps)):
            try:
                t, _, _ = T.read(p)
            except Exception:
                continue
            if t["title"] and t["artist"]:
                by_name.setdefault((norm(t["artist"]), norm(t["title"])), []).append(i)
                ver[i] = versions(p, t["title"])
    for idx in by_name.values():
        for x in range(len(idx)):
            for y in range(x + 1, len(idx)):
                i, j = idx[x], idx[y]
                if ver[i] != ver[j]:
                    continue  # "Extended Version" vs the normal one: keep both
                if root(i) != root(j) and similarity(fps[i][2], fps[j][2], max_shift=500) >= 0.8:
                    parent[root(j)] = root(i)

    groups = {}
    for i, (p, _, _) in enumerate(fps):
        groups.setdefault(root(i), []).append(p)
    return [g for g in groups.values() if len(g) > 1]


def run(root, move_to=None, extra=(), log=print, exclude=()):
    from .cli import find_audio
    if not shutil.which("fpcalc"):
        log("dupes needs fpcalc: install chromaprint (e.g. 'chromaprint' or 'libchromaprint-tools')")
        return
    exclude = list(exclude)
    if move_to and _inside(os.path.abspath(move_to), root):
        # the dupes folder inside the library: don't count what's already in it
        exclude.append(os.path.relpath(os.path.abspath(move_to), root))
    files, _ = find_audio(root, exclude)
    files += [os.path.abspath(p) for p in extra if os.path.isfile(p)]
    groups = find_groups(files, progress=log)
    plan = []
    for g in groups:
        infos = {p: info(p) for p in g}
        keep = max(g, key=lambda p: keep_rank(p, infos[p]))
        plan.append((keep, [p for p in g if p != keep], infos))

    n_extra = sum(len(r) for _, r, _ in plan)
    for keep, remove, infos in sorted(plan):
        def fmt(p, infos=infos):
            return (f'{os.path.relpath(p, os.path.dirname(root))}  '
                    f'({infos[p]["bitrate"]} kbps, {infos[p]["filled"]}/6 tags)')
        log(f"KEEP    {fmt(keep)}")
        for p in remove:
            log(f"  dupe  {fmt(p)}")
    log(f"\n{len(plan)} songs stored more than once; {n_extra} extra copies")

    if move_to and plan:
        move_plan(plan, root, move_to, log)


def _inside(path, folder):
    return os.path.normcase(path).startswith(os.path.normcase(folder.rstrip(os.sep) + os.sep))


def move_plan(plan, root, move_to, log=print):
    """Move the extra copies to move_to (keeping their folder layout) and, when the best
    copy lives outside the library, put it where the library copy was. Every move is
    added to move_to/moved.json as it happens, so `song-tagger undo` can reverse it."""
    from .backup import move, unique_path
    os.makedirs(move_to, exist_ok=True)
    n = 0
    with open(os.path.join(move_to, "moved.json"), "a", encoding="utf-8") as record:
        def do_move(src, dest):
            nonlocal n
            move(src, dest)
            record.write(json.dumps({"from": src, "to": dest}, ensure_ascii=False) + "\n")
            record.flush()
            n += 1

        for keep, remove, _ in plan:
            slot = None  # where the library copy was, for a better copy from outside
            for p in remove:
                if _inside(p, root):
                    rel = os.path.relpath(p, root)
                    slot = slot or os.path.join(os.path.dirname(p), os.path.basename(keep))
                else:
                    rel = os.path.join("_outside_library", os.path.basename(p))
                try:
                    # never overwrite an earlier copy: "x (2).mp3", "x (3).mp3"...
                    do_move(p, unique_path(os.path.join(move_to, rel)))
                except OSError as e:
                    log(f"  ERROR moving {p}: {e}")
            if not _inside(keep, root) and slot:
                # done after the library copy left, so a same-named file can take its place
                dest = unique_path(slot)
                try:
                    do_move(keep, dest)
                    log(f"Moved the better copy into the library: {dest}")
                except OSError as e:
                    log(f"  ERROR moving {keep} into the library: {e}")
    log(f"Moved {n} files (list in {os.path.join(move_to, 'moved.json')}; "
        "song-tagger undo that file to put them back)")
