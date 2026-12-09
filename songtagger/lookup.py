"""Online lookups: iTunes Search (text) and AcoustID (audio fingerprint), cached."""
import json
import os
import re
import subprocess
import sys
import time

import requests

from .parse import VERSION_RE, coverage, sim, token_f1

UA = "song-tagger/0.1 (personal music library tagger)"


class LookupUnavailable(RuntimeError):
    """The service can't be reached or keeps refusing: no point trying the next song."""


class Http:
    """requests wrapper with a JSON disk cache and per-host rate limiting."""

    def __init__(self, cache_path, intervals):
        self.cache_path = cache_path
        self.intervals = intervals  # host -> min seconds between calls
        self.last = {}
        self.cache = {}
        try:
            if cache_path:  # None: no disk cache
                with open(cache_path, encoding="utf-8") as fh:
                    self.cache = json.load(fh)
        except FileNotFoundError:
            pass
        except ValueError:  # half-written or corrupt cache: start over rather than crash
            print(f"warning: ignoring unreadable cache {cache_path}", file=sys.stderr)
        self.s = requests.Session()
        self.s.headers["User-Agent"] = UA
        self.dirty = 0

    def get_json(self, host, url, params=None, data=None, cache=True):
        # The AcoustID API key ("client") is left out of the cache key: it is a secret,
        # and a new key must not make every cached answer miss.
        payload = {k: v for k, v in (params or data or {}).items() if k != "client"}
        key = url + "?" + json.dumps(payload, sort_keys=True)
        if cache and key in self.cache:
            return self.cache[key]
        last_problem = "no answer"
        for attempt in range(5):
            wait = self.intervals.get(host, 0) - (time.time() - self.last.get(host, 0))
            if wait > 0:
                time.sleep(wait)
            self.last[host] = time.time()
            try:
                r = (self.s.post(url, data=data, timeout=30) if data
                     else self.s.get(url, params=params, timeout=30))
            except requests.RequestException as e:
                last_problem = f"can't connect ({type(e).__name__})"
                time.sleep(2 ** attempt)  # 1+2+4+8+16 s: a dropped Wi-Fi often comes back
                continue
            if r.status_code in (403, 429, 503):  # rate limited: back off
                last_problem = f"the server keeps refusing (HTTP {r.status_code})"
                time.sleep(20 * (attempt + 1))
                continue
            if r.status_code == 400 and "json" in r.headers.get("content-type", ""):
                return r.json()  # API-level error (e.g. bad key): let the caller report it
            r.raise_for_status()
            out = r.json()
            if cache:
                self.cache[key] = out
                self.dirty += 1
                if self.dirty >= 10:
                    self.flush()
            return out
        raise LookupUnavailable(f"{host}: {last_problem}")

    def get_bytes(self, url):
        r = self.s.get(url, timeout=60)
        r.raise_for_status()
        return r.content

    def flush(self):
        """Merge our entries into the cache file. Safe with several runs at once:
        each writes its own temp file and the rename is atomic."""
        if not self.cache_path or not self.dirty:
            return
        os.makedirs(os.path.dirname(self.cache_path), exist_ok=True)
        try:
            with open(self.cache_path, encoding="utf-8") as fh:
                on_disk = json.load(fh)
        except (OSError, ValueError):
            on_disk = {}
        on_disk.update(self.cache)
        self.cache = on_disk
        tmp = f"{self.cache_path}.{os.getpid()}.tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(self.cache, fh)
        os.replace(tmp, self.cache_path)
        self.dirty = 0


# ---------------- iTunes ----------------

def itunes_search(http, term, country):
    j = http.get_json("itunes", "https://itunes.apple.com/search",
                      {"term": term, "media": "music", "entity": "song",
                       "limit": 15, "country": country})
    out = []
    for r in j.get("results", []):
        if r.get("wrapperType") != "track":
            continue
        tn, tc = r.get("trackNumber"), r.get("trackCount")
        art = r.get("artworkUrl100", "")
        out.append({
            "source": "itunes",
            "title": r.get("trackName", ""),
            "artist": r.get("artistName", ""),
            "album": r.get("collectionName", ""),
            "albumartist": r.get("collectionArtistName") or r.get("artistName", ""),
            "date": (r.get("releaseDate") or "")[:4],
            "genre": r.get("primaryGenreName", ""),
            "tracknumber": f"{tn}/{tc}" if tn and tc else (str(tn) if tn else ""),
            "duration": (r.get("trackTimeMillis") or 0) / 1000,
            "cover_url": art.replace("100x100bb", "600x600bb") if art else "",
            "compilation": (r.get("collectionArtistName") or "").lower() == "various artists",
        })
    return out


def score(cand, hints, duration):
    """0..1 confidence that `cand` is the song in the file."""
    def text_score(h_title, h_artist):
        t = max(sim(cand["title"], h_title), token_f1(cand["title"], h_title))
        if h_artist:
            a = max(sim(cand["artist"], h_artist), token_f1(cand["artist"], h_artist),
                    coverage(cand["artist"], hints.context),
                    # "Hamrahi - Mujhko Apne Gale Laga Lo": the first part is the film
                    coverage(h_artist, cand["album"]))
        else:
            a = max(coverage(cand["artist"], hints.context),
                    0.9 * coverage(cand["album"], hints.context), 0.5)
        combined = token_f1(f'{cand["title"]} {cand["artist"]}', hints.context)
        return max(0.6 * t + 0.4 * a, combined if t > 0.5 else 0), t, a

    text, t, a = text_score(hints.title, hints.artist)
    if hints.artist and not hints.artist_known:
        # "Leave Out All The Rest - Linkin Park": the name may be "Title - Artist"
        text, t, a = max((text, t, a), text_score(hints.artist, hints.title))

    if duration and cand.get("duration"):
        d = abs(duration - cand["duration"])
        dur = 1.0 if d <= 3 else 0.8 if d <= 8 else 0.4 if d <= 20 else 0.0
    else:
        dur = 0.6
    conf = 0.8 * text + 0.2 * dur
    if dur == 0.0 and text < 0.9:
        conf -= 0.15  # length way off and names not a clear match: likely another song
        # (a clear name match with a long length is usually a music video with an intro)

    # "Slowed Remix", "(Live)", "Karaoke Version"... when the file says nothing of the sort
    ctx_versions = {m[1].lower() for m in VERSION_RE.finditer(hints.context)}
    cand_versions = {m[1].lower() for m in VERSION_RE.finditer(f'{cand["title"]} {cand["album"]}')}
    if cand_versions - ctx_versions:
        conf -= 0.25

    year = int(cand["date"]) if str(cand.get("date", "")).isdigit() else None
    if year and hints.year and abs(year - hints.year) <= 1:
        conf += 0.05
    if year and hints.year_range and hints.year_range[0] - 1 <= year <= hints.year_range[1] + 1:
        conf += 0.05
    if cand.get("compilation"):
        conf -= 0.03
    if not hints.artist_known and a < 0.8:
        conf = min(conf, 0.7)  # title-only guess: always ask for a human look
    return max(0.0, min(1.0, conf))


def best_itunes(http, hints, duration, country):
    scored = []
    for q in hints.queries:
        for c in itunes_search(http, q, country):
            scored.append((score(c, hints, duration), c))
        if scored and max(s for s, _ in scored) >= 0.9:
            break
    if not scored:
        return None, 0.0
    top = max(s for s, _ in scored)
    # Among near-equal matches prefer the original release: not a compilation, earliest year.
    near = [(s, c) for s, c in scored if s >= top - 0.03]
    edition = re.compile(r"deluxe|edition|bonus|expanded|remaster|anniversary|greatest|best of|"
                         r"hits|collection|essential", re.I)
    s, c = min(near, key=lambda x: (x[1].get("compilation", False),
                                    bool(edition.search(x[1]["album"])),
                                    x[1]["date"] or "9999", -x[0]))
    # Original release year: earliest year among the good matches for the same song
    # (reissues, anniversary editions and compilations come later).
    same = [x for sc, x in scored if sc >= top - 0.1 and x["date"].isdigit()
            and sim(x["title"], c["title"]) >= 0.8]
    c = dict(c, orig_year=min((x["date"] for x in same), default=c["date"]))
    return c, s


# ---------------- AcoustID ----------------

def fingerprint(path):
    """(duration, fingerprint) or None. Raises FileNotFoundError if fpcalc isn't installed."""
    try:
        out = subprocess.run(["fpcalc", "-json", path], capture_output=True, text=True,
                             timeout=120)
    except subprocess.TimeoutExpired:
        return None
    if out.returncode != 0:
        return None
    j = json.loads(out.stdout)
    return int(j["duration"]), j["fingerprint"]


def acoustid_lookup(http, path, key):
    fp = fingerprint(path)
    if not fp:
        return None
    dur, fpr = fp
    j = http.get_json("acoustid", "https://api.acoustid.org/v2/lookup",
                      data={"client": key, "duration": dur, "fingerprint": fpr,
                            "meta": "recordings releasegroups releases tracks"})
    if j.get("status") != "ok":
        raise RuntimeError(f"AcoustID error: {(j.get('error') or {}).get('message', j)}")
    best = None
    for res in j.get("results", []):
        if res.get("score", 0) < 0.75:
            continue
        for rec in res.get("recordings", []):
            if not rec.get("title") or not rec.get("artists"):
                continue
            n_rel = sum(len(rg.get("releases", [])) for rg in rec.get("releasegroups", []))
            if best is None or (res["score"], n_rel) > (best[0], best[1]):
                best = (res["score"], n_rel, rec)
    if not best:
        return None
    sc, _, rec = best
    artist = "".join(a["name"] + a.get("joinphrase", "") for a in rec["artists"])
    cand = {"source": "acoustid", "title": rec["title"], "artist": artist,
            "duration": rec.get("duration") or dur, "score": sc,
            "album": "", "albumartist": "", "date": "", "tracknumber": "",
            "genre": "", "cover_url": ""}

    # Earliest year over every release = original release year.
    # Album fields come from the earliest plain studio album, if any.
    years, albums = [], []
    for rg in rec.get("releasegroups", []):
        plain = rg.get("type") == "Album" and not rg.get("secondarytypes")
        for rel in rg.get("releases", []):
            y = (rel.get("date") or {}).get("year")
            if y:
                years.append(y)
            if plain:
                albums.append((y or 9999, rg, rel))
    if years:
        cand["date"] = str(min(years))
    if albums:
        _, rg, rel = min(albums, key=lambda x: x[0])
        cand["album"] = rg.get("title") or rel.get("title", "")
        cand["albumartist"] = "".join(a["name"] + a.get("joinphrase", "")
                                      for a in rg.get("artists", [])) or artist
        pos = next(((t["position"], m.get("track_count", "")) for m in rel.get("mediums", [])
                    for t in m.get("tracks", []) if t.get("position")), None)
        if pos:
            cand["tracknumber"] = f"{pos[0]}/{pos[1]}".rstrip("/")
        if rel.get("id"):
            cand["cover_url"] = f'https://coverartarchive.org/release/{rel["id"]}/front-500'
    return cand
