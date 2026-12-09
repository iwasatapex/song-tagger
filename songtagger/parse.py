"""Turn messy filenames, tags and folder names into search hints; compare strings."""
import os
import re
import unicodedata
from dataclasses import dataclass, field
from difflib import SequenceMatcher

NOISE = [
    r"[-(\[]?\s*(https?://)?www\.[^\s)\]]+\s*[)\]]?",
    r"songslover\.\w+",
    r"official\s+(hd\s+)?(music\s+|lyrical?\s+|lyric\s+|full\s+)?(video|audio)(\s+song)?",
    r"(best\s+)?full\s+(audio|video)(\s+song)?",
    r"full\s+song",
    r"(best\s+)?(video|audio)\s+song",
    r"lyrical(\s+video)?",
    r"lyrics?\s+video",
    r"with\s+lyrics",
    r"\d{2,3}\s*kbps(\s+cbr)?",
    r"\b(128|192|256|320)k\b",
    r"\b(hd|hq|4k)\b",
    r"\bnew\s+song\b",
    r"latest(\s+\w+)?\s+songs?(\s+\d{4})?",
    r"\bmp3\b",
    r"\blyrics?\b",
    r"_?\bcbr\b(_?\d+k)?",
    # "RednexMusic.com", "SongsLover pk". Only "com"/"pk" after a space: "Falling in Love",
    # "Born in the USA" and "Safety Net" are song titles, not site names.
    r"\b[\w-]+(?:\.(?:com|net|org|pk|in)|\s(?:com|pk))\b",
    r"#\w+",                                       # hashtags
    r"\d+\s+years?\s+ago",
    r"\bwidescreen\b",
    r"[♫♪♥❤★☆►▶✔️]+",
    r"\b(full\s+)?(hd|4k|720p|1080p|hq)(\s+(video|audio))?(\s+songs?)?\b",
    r"\bfull\s+video\b",
    r"वीडियो\s*सों?ग",
    r"(official\s+)?(music\s+)?album\b",
    r"\b\d0\s*['’]?\s*s\s+(hindi\s+|romantic\s+|bollywood\s+)?(hits|songs?)\b",
    r"\b(old\s+)?(hindi|bollywood|punjabi|romantic)\s+(hit\s+)?songs?\b",
    r"\bsuper\s*hits?\b",
    r"\.{3,}",
]
NOISE_RE = re.compile("|".join(NOISE), re.I)

# Values that carry no information about the song (download-site stamps, placeholders).
JUNK_RE = re.compile(
    r"www\.|https?://|\.(com|pk|cc|net|info|biz|me)\b|songslover|mymp3song|pagalworld|djmaza"
    r"|mr-?jatt|downloadming|songs\.pk|^genre:?$|^(music|other|none|misc)$|^unknown(\s+(artist|album|title|genre))?$"
    r"|^track\s*\d+$|^untitled$|^various$",
    re.I)
# Version words: a candidate containing one the file doesn't mention is a different recording.
VERSION_RE = re.compile(r"\b(remix|slowed|reverb|sped\s*up|lo-?fi|live|acoustic|karaoke|"
                        r"instrumental|cover|unplugged|mashup|8d|reprise|demo|version|mix|"
                        r"workout|tribute|made famous|extended|sped|mono)(es|ed)?\b", re.I)


def is_junk(value):
    return bool(value) and bool(JUNK_RE.search(value))


def is_messy(value):
    """A YouTube/download-site style string rather than a clean tag value."""
    if not value:
        return False
    # An ellipsis alone ("...Baby One More Time", "Wait...") is part of real titles.
    noisy = any(m.group(0).strip(" .") for m in NOISE_RE.finditer(value))
    return bool(is_junk(value) or noisy or "|" in value or "_" in value or "\ufeff" in value)


@dataclass
class Hints:
    title: str = ""
    artist: str = ""             # best guess at the artist
    artist_known: bool = False   # True if it came from clean tags or a fingerprint
    queries: list = field(default_factory=list)
    context: str = ""            # every word we know about the file
    year: int | None = None      # exact year from a "2005" folder
    year_range: tuple | None = None  # from a "2011-2015" folder


def clean_name(s):
    s = s.replace("\ufeff", "")
    s = re.sub(r"_{2,}|\s_\s|\s:\s|：", " | ", s).replace("_", " ")   # YouTube "|" stand-ins
    s = NOISE_RE.sub(" ", s)
    s = re.sub(r"[\(\[]\s*[\)\]]", " ", s)         # empty brackets left behind
    s = re.sub(r"(\s*\|\s*)+", " | ", s)
    s = re.sub(r"\s+", " ", s).strip(" -|.")
    return s


def strip_track_number(s):
    """Drop a leading track number, unless the number is the whole first segment ("295 | ...")."""
    m = re.match(r"^\s*\d{1,3}\s*(?:[.\-)]\s*-?\s*|\s+(?=\S))", s)
    if not m or s[m.end():].lstrip().startswith("|"):
        return s
    return s[m.end():].strip()


def split_name(s):
    """'01. Artist - Title | extra | extra' -> (artist, title, [extra...])."""
    pipes = [p.strip(" -–—") for p in re.split(r"[|｜│]", s)]
    pipes = [p for p in pipes if p]
    first = re.split(r"\s[-–—]\s", pipes[0] if pipes else s)
    first = [x.strip(" -") for x in first if x.strip(" -")]
    if len(first) >= 2:
        return first[0], " ".join(first[1:]), pipes[1:]
    return "", (first[0] if first else s), pipes[1:]


def qclean(s):
    """Search-engine friendly query: no brackets, no 'feat. X', no separators."""
    s = re.sub(r"[\(\[\{].*?[\)\]\}]", " ", s)
    s = re.sub(r"\b(feat|ft|featuring)\b\.?.*?(?=\s[-|]\s|$)", " ", s, flags=re.I)
    s = re.sub(r"[|｜\-–—_,&]", " ", s)
    return " ".join(s.split())


def folder_hints(path, root):
    rel = os.path.relpath(os.path.dirname(path), root)
    parts = [] if rel == "." else rel.split(os.sep)
    year = yrange = None
    artist = ""
    for i, p in enumerate(parts):
        if re.fullmatch(r"(19|20)\d\d", p):
            year = int(p)
        elif m := re.fullmatch(r"((?:19|20)\d\d)\s*-\s*((?:19|20)\d\d)", p):
            yrange = (int(m[1]), int(m[2]))
        if p.lower() == "artist" and i + 1 < len(parts):
            artist = parts[i + 1]
    return parts, year, yrange, artist


def build_hints(path, root, tags):
    stem = os.path.splitext(os.path.basename(path))[0]
    folders, year, yrange, folder_artist = folder_hints(path, root)
    t_title, t_artist = tags.get("title", ""), tags.get("artist", "")
    messy = is_messy(t_title) or is_messy(t_artist)

    # Parse the tag title if there is one (cleaned like a filename), else the filename.
    src = t_title if t_title and not is_junk(clean_name(t_title)) else stem
    raw = clean_name(src)
    nonum = strip_track_number(raw)
    artist_guess, title_guess, extra = split_name(nonum)

    h = Hints(year=year, year_range=yrange)
    h.title = title_guess
    if t_artist and not messy and not is_junk(t_artist):
        h.artist, h.artist_known = t_artist, True
    else:
        h.artist = artist_guess or (clean_name(t_artist) if t_artist and not is_junk(t_artist)
                                    else "") or folder_artist
    h.context = " ".join([clean_name(stem), raw, clean_name(t_artist),
                          tags.get("album", "") if not is_junk(tags.get("album", "")) else "",
                          *folders])

    t, q = qclean(h.title), []
    if h.artist:
        q.append(f"{qclean(h.artist)} {t}")
    if folder_artist and folder_artist != h.artist:
        q.append(f"{qclean(folder_artist)} {t}")
    if extra:
        q.append(f"{t} {qclean(extra[0])}")
    q.append(t)
    latin = " ".join(w for w in t.split() if w.isascii())
    if latin and latin != t and len(latin) >= 4:
        q.append(latin)  # "जरा नज़रों से Zara Nazro Se Kehdo Ji" -> "Zara Nazro Se Kehdo Ji"
    if re.match(r"^[1-9]\d*\s+\S", raw) and nonum != raw:
        q.append(qclean(raw))  # the leading number might be part of the title
    seen, h.queries = set(), []
    for s in q:
        s = " ".join(s.split())
        if s and s.lower() not in seen:
            seen.add(s.lower())
            h.queries.append(s)
    return h


# ---------- string similarity ----------

def norm(s, strip_extra=True):
    s = unicodedata.normalize("NFKD", s or "")
    s = "".join(c for c in s if not unicodedata.combining(c)).lower()
    if strip_extra:
        s = re.sub(r"[\(\[\{].*?[\)\]\}]", " ", s)
        s = re.sub(r"\b(feat|ft|featuring)\b.*", " ", s)
    s = s.replace("&", " and ")
    s = re.sub(r"[^\w\s]", " ", s).replace("_", " ")
    return " ".join(s.split())


def tokens(s, strip_extra=False):
    return set(norm(s, strip_extra).split()) - {"the", "a", "and", "of"}


def sim(a, b):
    a, b = norm(a), norm(b)
    if not a or not b:
        return 0.0
    return 1.0 if a == b else SequenceMatcher(None, a, b).ratio()


def token_f1(a, b):
    ta, tb = tokens(a, True), tokens(b, True)
    inter = len(ta & tb)
    if not inter:
        return 0.0
    p, r = inter / len(ta), inter / len(tb)
    return 2 * p * r / (p + r)


def coverage(part, whole):
    """Fraction of `part`'s words that appear in `whole`."""
    tp, tw = tokens(part, True), tokens(whole)
    return len(tp & tw) / len(tp) if tp else 0.0


REMASTER_RE = re.compile(
    r"\s*[\(\[][^\)\]]*\bremaster(ed)?\b[^\)\]]*[\)\]]"
    r"|\s+[-–]\s+(\d{4}\s+)?(digital(ly)?\s+)?remaster(ed)?(\s+\d{4})?(\s+version)?\s*$", re.I)


def tidy_title(t):
    """'Space Oddity [2009 Remaster]' / 'Dream On - Remastered 2011' -> plain title."""
    return REMASTER_RE.sub("", t).strip() or t
