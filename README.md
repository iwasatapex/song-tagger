# song-tagger

[![tests](https://github.com/iwasatapex/song-tagger/actions/workflows/tests.yml/badge.svg)](https://github.com/iwasatapex/song-tagger/actions/workflows/tests.yml)

Fills in missing song information (title, artist, album, album artist, year, genre,
track number, cover art) in a music folder. It never changes anything without a review step.

## How it works

1. **Identify the song**
   - If you give it an AcoustID key, it fingerprints the audio (`fpcalc`). This finds the
     right song even when the file is just called `Zombie.mp3`.
   - Otherwise it cleans up the filename and existing tags and searches iTunes. It removes
     junk such as `(www.SongsLover.pk)`, `Official Video`, `_256k`, track numbers and
     YouTube `|` segments. Each result is scored on title, artist and track length, with
     penalties for remix, live, slowed or karaoke versions the file doesn't mention.
   - Folder names are used as hints: `Artist/Aerosmith/…` gives the artist and
     `Year Wise/2005/…` gives the year.
2. **Fill only what's missing.** Existing tags are kept. The exception is values that are
   clearly junk: site stamps (`www.SongsLover.pk`, `http://MyMp3Song.Com`), placeholders
   (`Genre:`, `Music`), and YouTube-style titles together with the channel name used as the
   artist. Those are replaced, and the plan lists each one in the `replacing` column.
   Use `--keep-junk` to keep them.
3. **Review, then apply.** `plan` writes a CSV and changes nothing. `apply` writes the rows
   you approved and saves a backup, and `undo` restores the files from that backup.

## Setup

Needs Python 3.10 or newer. Works on Linux, macOS and Windows.

Linux / macOS:

```sh
git clone https://github.com/iwasatapex/song-tagger
cd song-tagger
python3 -m venv .venv && .venv/bin/pip install .
source .venv/bin/activate          # fish: source .venv/bin/activate.fish
```

Windows (PowerShell):

```powershell
git clone https://github.com/iwasatapex/song-tagger
cd song-tagger
py -m venv .venv; .venv\Scripts\pip install .
.venv\Scripts\Activate.ps1
```

Use `pip install -e .` instead if you want to edit the code.

External tools, needed only for some features:

| tool | used for | Linux | macOS | Windows |
|------|----------|-------|-------|---------|
| `fpcalc` (Chromaprint) | AcoustID fingerprinting, `dupes` | package `chromaprint` or `libchromaprint-tools` | `brew install chromaprint` | download from <https://acoustid.org/chromaprint> and put `fpcalc.exe` on your PATH |
| `ffprobe` (FFmpeg) | `dupes` (compares bitrates) | package `ffmpeg` | `brew install ffmpeg` | `winget install ffmpeg` |

Optional but strongly recommended: get a free AcoustID key at
<https://acoustid.org/new-application> and set it:

```sh
export ACOUSTID_API_KEY=yourkey          # bash/zsh
set -Ux ACOUSTID_API_KEY yourkey         # fish
setx ACOUSTID_API_KEY yourkey            # Windows (open a new terminal afterwards)
```

## Usage

With the virtual environment active, start the interactive menu:

```sh
song-tagger
```

The menu covers scanning, planning, applying, duplicate detection, renaming, and
undoing changes. Long steps (reading tags, looking songs up, applying,
fingerprinting) show a progress bar with the percentage done and the time left. You can also pass command arguments directly:

```sh
song-tagger scan                       # what's missing, per folder (default ~/Music)
song-tagger plan -o plan.csv           # look everything up (≈3 s/file, cached)
#   open plan.csv in a spreadsheet: 'auto' rows will be applied,
#   change 'review' -> 'yes' to approve, 'no' to skip, or edit any value
song-tagger apply plan.csv --dry-run   # show exactly what would be written
song-tagger apply plan.csv             # write it (prints the undo command)
song-tagger undo <backup file>         # revert, using the path apply printed
#   (in the menu, "Undo changes" lists your recent applies and renames to pick from)
```

Without the `song-tagger` command, `python3 run.py` or `python -m songtagger` from the
source folder does the same (the dependencies must still be installed).

**Spreadsheets.** The plan is a UTF-8 CSV that LibreOffice and Excel both open with
non-Latin titles intact. If you edit it in Excel, save with *Save As > CSV UTF-8*.
Excel likes to turn track numbers such as `4/12` into dates; `apply` notices values that
are no longer a valid track number or year and skips just that field.

Useful `plan` options: `--only "Hindi Songs"` (path filter), `--limit 20` (test run),
`--threshold 0.8` (minimum confidence for `auto`), `--country GB` (iTunes store; the
default comes from your system region, or set `SONG_TAGGER_COUNTRY`), `--no-cover`, `-x "Folder"` (exclude a folder, repeatable).
`--redo plan.csv` looks up only that plan's `review`, `nomatch`, `error` and `no` rows
again and updates the plan in place, keeping your decisions on the other rows.
Without `--redo`, an existing plan with the same name is kept as
`plan-previous-<date>.csv` before the new one is written, so your edits are never lost.

Other commands:

```sh
song-tagger dupes --move-to ~/Music-dupes   # same recording stored twice
song-tagger rename --from-plan plan.csv     # preview "Artist - Title.mp3" names
song-tagger rename --from-plan plan.csv --apply
```

`dupes` keeps the best copy (lossless, then bitrate, then most complete tags) and only
lists the others unless you pass `--move-to`, which moves them there (keeping the folder
layout and never overwriting a file) and records every move in `moved.json` in that
folder; `song-tagger undo <that folder>/moved.json` puts them back. `rename --format`
accepts `{artist}`, `{title}`, `{album}`, `{year}` and `{track}`. A rename can be
reverted with `undo` like an apply.

Every apply, rename and move is recorded the moment it happens, so even a run that is
interrupted or killed halfway can be undone.

### Plan actions

| action    | meaning                                                                |
|-----------|------------------------------------------------------------------------|
| `auto`    | confident match (≥ threshold); applied unless you change it            |
| `review`  | plausible match; check the `matched` column, set to `yes` to apply     |
| `nomatch` | nothing found online                                                   |
| `nothing` | found, but there was nothing missing to fill                           |

## Where files are kept

Lookups are cached, so a second `plan` run is fast. The cache and the backups that
`undo` uses are kept per user:

| | cache | backups |
|-|-------|---------|
| Linux | `~/.cache/song-tagger/` | `~/.local/share/song-tagger/backups/` |
| macOS | `~/Library/Caches/song-tagger/` | `~/Library/Application Support/song-tagger/backups/` |
| Windows | `%LOCALAPPDATA%\song-tagger\cache\` | `%LOCALAPPDATA%\song-tagger\data\backups\` |

Set `SONG_TAGGER_HOME` to keep both somewhere else. A cache in the source folder's
`.cache/` from an earlier version is copied over on first use.

## Tests

```sh
pip install -e '.[test]' && python -m pytest
```

## Limits

- `.webm`, `.wma` and `.wav` files can't hold tags with this tool and are skipped.
- Files that `mutagen` can't read (corrupt MP3s) are listed by `scan` and skipped.
- Without an AcoustID key, a file named only by its title (no artist anywhere) is always
  marked `review`, because a title alone can match the wrong song.

## License

MIT; see [LICENSE](LICENSE). Lookups use the public iTunes Search API and AcoustID, which
have their own terms of use.
