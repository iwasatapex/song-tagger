"""Undo logs, moves and downloads: the parts that touch your files."""
import json
import os

from songtagger import backup
from songtagger.tags import is_image


def test_backup_log_is_written_as_it_goes(tmp_path):
    log = backup.BackupLog(str(tmp_path), "backup")
    log.add({"file": "a"})
    # readable before close(): a run killed now can still be undone
    assert backup.load(log.path) == [{"file": "a"}]
    log.add({"file": "b"})
    log.close()
    assert [e["file"] for e in backup.load(log.path)] == ["a", "b"]


def test_backup_log_creates_nothing_when_unused(tmp_path):
    backup.BackupLog(str(tmp_path), "backup").close()
    assert os.listdir(tmp_path) == []


def test_load_old_format_and_half_written_line(tmp_path):
    old = tmp_path / "backup-old.json"
    old.write_text(json.dumps([{"file": "x"}]), encoding="utf-8")
    assert backup.load(old) == [{"file": "x"}]
    cut = tmp_path / "cut.jsonl"
    cut.write_text('{"file": "a"}\n{"file": "b"}\n{"fi', encoding="utf-8")
    assert backup.load(cut) == [{"file": "a"}, {"file": "b"}]


def test_unique_path(tmp_path):
    p = tmp_path / "Song.mp3"
    assert backup.unique_path(str(p)) == str(p)
    p.write_text("1")
    (tmp_path / "Song (2).mp3").write_text("2")
    assert backup.unique_path(str(p)) == str(tmp_path / "Song (3).mp3")


def test_dupes_never_overwrite_and_keep_the_song_in_the_library(tmp_path):
    from songtagger.dupes import move_plan
    lib, outside, dupes = tmp_path / "lib", tmp_path / "Downloads", tmp_path / "dupes"
    (lib / "A").mkdir(parents=True)
    outside.mkdir()
    (lib / "A" / "Song.mp3").write_text("library copy")
    (outside / "Song.mp3").write_text("better copy")
    # an earlier run already stashed a copy with this name
    (dupes / "A").mkdir(parents=True)
    (dupes / "A" / "Song.mp3").write_text("earlier dupe")

    keep, remove = str(outside / "Song.mp3"), [str(lib / "A" / "Song.mp3")]
    move_plan([(keep, remove, {})], str(lib), str(dupes), log=lambda *_: None)

    assert (lib / "A" / "Song.mp3").read_text() == "better copy"      # song still in library
    assert (dupes / "A" / "Song.mp3").read_text() == "earlier dupe"   # not overwritten
    assert (dupes / "A" / "Song (2).mp3").read_text() == "library copy"

    # and `undo moved.json` puts everything back
    backup.undo_moves(backup.load(dupes / "moved.json"), log=lambda *_: None)
    assert (lib / "A" / "Song.mp3").read_text() == "library copy"
    assert (outside / "Song.mp3").read_text() == "better copy"


def test_cover_must_be_an_image():
    assert is_image(b"\xff\xd8\xff\xe0" + b"0" * 10)
    assert is_image(b"\x89PNG\r\n\x1a\n" + b"0" * 10)
    assert not is_image(b"<html>Not found</html>") and not is_image(b"")
