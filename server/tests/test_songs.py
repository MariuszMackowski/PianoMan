import io
import zipfile
from pathlib import Path

import pytest

from app.musicxml import ScoreError, parse_meta, unpack
from app.songs import SongStore, file_digest

FIXTURE = (Path(__file__).parent / "fixtures" / "ode_to_joy.musicxml").read_bytes()


def make_mxl(xml, with_container=True):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        if with_container:
            zf.writestr("META-INF/container.xml",
                        '<container><rootfiles><rootfile full-path="score/main.xml"/></rootfiles></container>')
        zf.writestr("score/main.xml", xml)
    return buf.getvalue()


def test_parse_meta_reads_fixture():
    meta = parse_meta(FIXTURE, "x")
    assert meta == {"title": "Oda do radości", "composer": "L. van Beethoven",
                    "beats": 4, "beat_type": 4, "tempo": 90.0, "measures": 16}


@pytest.mark.parametrize("with_container", [True, False])
def test_unpack_mxl_finds_score(with_container):
    assert unpack(make_mxl(FIXTURE, with_container)) == FIXTURE


def test_unpack_passes_plain_xml_through():
    assert unpack(FIXTURE) is FIXTURE


@pytest.mark.parametrize("data", [b"not xml", b"<score-timewise/>", b"<score-partwise/>"])
def test_parse_meta_rejects_unusable_files(data):
    with pytest.raises(ScoreError):
        parse_meta(data, "x")


def test_store_add_persists_and_reloads(tmp_path):
    song = SongStore(tmp_path).add(make_mxl(FIXTURE), "Ode.mxl")
    reloaded = SongStore(tmp_path)
    assert reloaded.get(song["id"])["title"] == "Oda do radości"
    assert reloaded.score_path(song["id"]).read_bytes() == FIXTURE


def test_store_selection_is_normalised(tmp_path):
    store = SongStore(tmp_path)
    song = store.add(FIXTURE, "ode.musicxml")
    assert store.set_selection(song["id"], {"start": 5, "end": 2})["selection"] == {"start": 2, "end": 5}


def test_store_selection_outside_score_is_rejected(tmp_path):
    store = SongStore(tmp_path)
    song = store.add(FIXTURE, "ode.musicxml")
    with pytest.raises(ValueError):
        store.set_selection(song["id"], {"start": 0, "end": 16})


def test_store_score_path_ignores_unknown_ids(tmp_path):
    assert SongStore(tmp_path).score_path("../../etc/passwd") is None


def test_unpack_rejects_corrupt_mxl():
    data = bytearray(make_mxl(FIXTURE * 50))
    data[200:260] = b"\x00" * 60  # damage the compressed stream
    with pytest.raises(ScoreError):
        unpack(bytes(data))


def test_title_from_file_name_has_spaces_for_underscores(tmp_path):
    xml = FIXTURE.replace("<work-title>Oda do radości</work-title>".encode(), b"")
    song = SongStore(tmp_path).add(xml, "Romantic_Flight__Dragon.musicxml")
    assert song["title"] == "Romantic Flight Dragon"


def test_stored_file_name_titles_are_tidied_on_load(tmp_path):
    store = SongStore(tmp_path)
    song = store.add(FIXTURE, "Moja_Piosenka.musicxml")
    store.songs[song["id"]]["title"] = "Moja_Piosenka"  # as saved by an older version
    store._save_index()
    assert SongStore(tmp_path).get(song["id"])["title"] == "Moja Piosenka"


def test_older_plain_uploads_get_a_digest_on_load(tmp_path):
    store = SongStore(tmp_path)
    plain = store.add(FIXTURE, "Oda.musicxml")
    packed = store.add(make_mxl(FIXTURE), "Oda.mxl")
    for song in (plain, packed):
        del store.songs[song["id"]]["sha256"]  # as saved before duplicates were detected
    store._save_index()

    reloaded = SongStore(tmp_path)

    assert reloaded.find_by_digest(file_digest(FIXTURE))["id"] == plain["id"]
    assert reloaded.get(packed["id"])["sha256"] is None


def test_favorites_persist_across_restarts(tmp_path):
    SongStore(tmp_path).set_favorite("piece-menuet", True)
    assert SongStore(tmp_path).favorites == {"piece-menuet"}


def test_deleting_a_song_drops_its_star(tmp_path):
    store = SongStore(tmp_path)
    song = store.add(FIXTURE, "Oda.musicxml")
    store.set_favorite(song["id"], True)
    store.delete(song["id"])
    assert SongStore(tmp_path).favorites == set()


def test_favorites_file_that_is_not_a_list_is_ignored(tmp_path):
    (tmp_path / "favorites.json").write_text('"piece-menuet"')
    assert SongStore(tmp_path).favorites == set()
