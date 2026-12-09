"""Find the same recording stored more than once, by comparing audio fingerprints."""
import json
import os
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor

import numpy as np

from . import tags as T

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
    with ThreadPoolExecutor(os.cpu_count() or 4) as ex:
        fps = list(ex.map(lambda p: (p, raw_fingerprint(p)), files))
    fps = [(p, d, fp) for p, r in fps if r for d, fp in [r]]
    fps.sort(key=lambda x: x[1])
    progress(f"fingerprinted {len(fps)} files, comparing...")

    parent = list(range(len(fps)))

    def root(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i, (_, di, fi) in enumerate(fps):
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
    for i, (p, _, _) in enumerate(fps):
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
    for i, (p, d, _) in enumerate(fps):
        groups.setdefault(root(i), []).append(p)
    return [g for g in groups.values() if len(g) > 1]


def run(root, move_to=None, extra=(), log=print, exclude=()):
    from .cli import find_audio
    if not shutil.which("fpcalc"):
        log("dupes needs fpcalc: install chromaprint (e.g. 'chromaprint' or 'libchromaprint-tools')")
        return
    files, _ = find_audio(root, exclude)
    files += [p for p in extra if os.path.exists(p)]
    groups = find_groups(files, progress=log)
    plan = []
    for g in groups:
        infos = {p: info(p) for p in g}
        keep = max(g, key=lambda p: keep_rank(p, infos[p]))
        plan.append((keep, [p for p in g if p != keep], infos))

    n_extra = sum(len(r) for _, r, _ in plan)
    for keep, remove, infos in sorted(plan):
        fmt = lambda p: (f'{os.path.relpath(p, os.path.dirname(root))}  '
                         f'({infos[p]["bitrate"]} kbps, {infos[p]["filled"]}/6 tags)')
        log(f"KEEP    {fmt(keep)}")
        for p in remove:
            log(f"  dupe  {fmt(p)}")
    log(f"\n{len(plan)} songs stored more than once; {n_extra} extra copies")

    if move_to and plan:
        moved = []
        for keep, remove, _ in plan:
            if not keep.startswith(root + os.sep):
                # best copy lives outside the library (e.g. ~/Downloads): bring it in
                inside = [p for p in remove if p.startswith(root + os.sep)]
                if inside:
                    dest = os.path.join(os.path.dirname(inside[0]), os.path.basename(keep))
                    if not os.path.exists(dest):
                        shutil.move(keep, dest)
                        moved.append({"from": keep, "to": dest})
                        log(f"Moved the better copy into the library: {dest}")
            for p in remove:
                rel = (os.path.relpath(p, root) if p.startswith(root + os.sep)
                       else os.path.join("_outside_library", os.path.basename(p)))
                dest = os.path.join(move_to, rel)
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                if os.path.exists(dest):
                    base, ext = os.path.splitext(dest)
                    dest = f"{base} (dupe){ext}"
                shutil.move(p, dest)
                moved.append({"from": p, "to": dest})
        with open(os.path.join(move_to, "moved.json"), "a", encoding="utf-8") as fh:
            for m in moved:
                fh.write(json.dumps(m, ensure_ascii=False) + "\n")
        log(f"Moved {len(moved)} files to {move_to} (list in moved.json)")
