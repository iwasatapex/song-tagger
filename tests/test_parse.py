import os

from songtagger.parse import build_hints

R = "/m"
E = {"title": "", "artist": "", "album": ""}


def h(f, tags=E):
    return build_hints(f"{R}/{f}", R, tags)


def test_artist_title_with_track_number_and_site_noise():
    x = h("Year Wise/2005/05. 50 Cent - Candy Shop (www.SongsLover.com).mp3")
    assert (x.artist, x.title, x.year) == ("50 Cent", "Candy Shop", 2005)
    assert x.queries[0] == "50 Cent Candy Shop"


def test_feat_removed_from_queries():
    x = h("Year Wise/2011-2015/29 LMFAO feat. Lauren Bennett  GoonRock - Party Rock Anthem (feat. Lauren Bennett  Goonrock) (www.SongsLover.pk).mp3")
    assert x.queries[0] == "LMFAO Party Rock Anthem"
    assert x.year_range == (2011, 2015)


def test_numeric_title_kept():
    x = h("Recollection/295__Official_Video__Sidhu_Moose_Wala___The_Kidd___Moosetape___Latest_Punjabi_Song_2021.mp3")
    assert x.title == "295"
    assert "295 Sidhu Moose Wala" in x.queries


def test_underscored_youtube_name():
    x = h("Recollection/AAJ_DIN_CHADHEYA_-_Full_Audio_Song____Love_Aaj_Kal___Saif_Ali_Khan___Giselli_Monteiro.mp3")
    assert x.title == "AAJ DIN CHADHEYA" and x.artist == ""
    assert "AAJ DIN CHADHEYA Love Aaj Kal" in x.queries


def test_artist_folder_and_existing_tags():
    x = h("Artist/Aerosmith/05.Janie's Got A Gun.mp3")
    assert (x.artist, x.title) == ("Aerosmith", "Janie's Got A Gun")
    x = h("Recollection/foo.mp3", {"title": "Zombie", "artist": "The Cranberries", "album": ""})
    assert x.artist_known and x.queries[0] == "The Cranberries Zombie"


def test_rename_target():
    from songtagger.rename import target_for
    t = {"title": "Lose Yourself (From \"8 Mile\")", "artist": "Eminem", "album": "", "date": "2002",
         "tracknumber": "3/12", "genre": "", "albumartist": ""}
    dest, _ = target_for("/m/x/one shot.MP3", t, "{artist} - {title}")
    assert dest == os.path.join("/m/x", "Eminem - Lose Yourself (From '8 Mile').mp3")
    t2 = dict(t, title="Gangnam Style - www.SongsLover.pk")
    assert target_for("/m/a.mp3", t2, "{artist} - {title}")[0] is None
    t3 = dict(t, title="AC/DC: Live?")
    assert target_for("/m/a.mp3", t3, "{artist} - {title}")[0] == os.path.join("/m", "Eminem - AC-DC - Live.mp3")


def test_common_words_are_not_site_names():
    from songtagger.parse import clean_name, is_messy
    for t in ["Can't Help Falling in Love", "Born in the USA", "Safety Net", "Living in America"]:
        assert clean_name(t) == t
        assert not is_messy(t)
    assert clean_name("Candy Shop SongsLover pk") == "Candy Shop"
    assert clean_name("Zombie RednexMusic.com") == "Zombie"


def test_ellipsis_title_is_not_messy():
    from songtagger.parse import is_messy
    assert not is_messy("...Baby One More Time")
    assert is_messy("Song | Movie | Singer")


def test_junk_values():
    from songtagger.parse import is_junk
    assert is_junk("Unknown Artist") and is_junk("unknown") and is_junk("www.SongsLover.pk")
    assert not is_junk("Unknown Mortal Orchestra")
    assert not is_junk("Untitled (How Does It Feel)")


def test_rename_format_check():
    import pytest
    from songtagger.rename import check_format
    check_format("{track} {artist} - {title}")
    for bad in ["{artst} - {title}", "{title", "no fields"]:
        with pytest.raises(ValueError):
            check_format(bad)


def test_cache_key_has_no_api_key(tmp_path):
    from songtagger.lookup import Http
    (tmp_path / "c.json").write_text("")  # empty/corrupt cache must not crash
    http = Http(str(tmp_path / "c.json"), {})
    url = "https://api.acoustid.org/v2/lookup"
    http.cache[url + '?{"duration": 1}'] = {"status": "ok"}
    assert http.get_json("acoustid", url, data={"client": "SECRET", "duration": 1}) == {"status": "ok"}


def test_country_from_locale(monkeypatch):
    from songtagger import config
    for var in ("SONG_TAGGER_COUNTRY", "LC_ALL", "LC_MESSAGES", "LANG"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("LANG", "en_IN.UTF-8")
    assert config.default_country() == "IN"
    monkeypatch.setenv("LC_ALL", "de_DE@euro")
    assert config.default_country() == "DE"
    monkeypatch.setenv("SONG_TAGGER_COUNTRY", "gb")
    assert config.default_country() == "GB"
    assert config._region("C.UTF-8") is None and config._region("English_United States") is None
    assert config._region("en-US") == "US"


def test_app_dirs(monkeypatch, tmp_path):
    from songtagger import config
    monkeypatch.setenv("SONG_TAGGER_HOME", str(tmp_path))
    assert config.backup_dir() == str(tmp_path / "data" / "backups")
    assert config.cache_file().startswith(str(tmp_path / "cache"))


def test_plan_csv_from_excel(tmp_path):
    from songtagger.plancsv import read_plan, write_plan
    p = tmp_path / "p.csv"
    write_plan(p, ["action", "file", "title"], [{"action": "yes", "file": "/m/जरा.mp3", "title": "x"}])
    assert p.read_bytes().startswith(b"\xef\xbb\xbf")  # BOM so Excel reads UTF-8
    assert read_plan(p)[1][0]["file"] == "/m/जरा.mp3"
    # Excel in Europe: semicolons
    p.write_text("action;file;title\nYes;/m/a.mp3;Zombie\n", encoding="utf-8-sig")
    cols, rows = read_plan(p)
    assert rows[0]["title"] == "Zombie" and rows[0]["action"] == "Yes"


def test_spreadsheet_mangled_values():
    from songtagger.plancsv import fix_spreadsheet_value as f
    assert f("tracknumber", "4/12") == "4/12" and f("tracknumber", "08-Apr") is None
    assert f("date", "2005.0") == "2005" and f("date", "05-01-2005") is None
    assert f("title", "Anything") == "Anything"


def test_windows_reserved_names():
    from songtagger.rename import target_for
    t = {"title": "Con", "artist": "X", "album": "", "date": "", "tracknumber": "",
         "genre": "", "albumartist": ""}
    assert target_for("/m/a.mp3", t, "{title}")[0] == os.path.join("/m", "Con_.mp3")


def test_progress_bar():
    import io
    from songtagger.progress import Progress, fit, width_of
    out = io.StringIO()
    with Progress(10, "Looking up", stream=out, enabled=True) as bar:
        for _ in bar.track(range(9)):
            pass
        assert "90%" in bar.line(100) and "9/10" in bar.line(100)
        bar.update()
    assert "100%" in out.getvalue() and out.getvalue().endswith("\n")
    # off when not a terminal: nothing drawn
    quiet = io.StringIO()
    with Progress(5, stream=quiet) as bar:
        bar.update(5)
    assert quiet.getvalue() == ""
    # wide characters are measured in terminal columns
    assert width_of("竹内まりや") == 10 and width_of("e\u0301") == 1
    assert width_of(fit("竹内まりや Plastic Love", 8)) <= 8
