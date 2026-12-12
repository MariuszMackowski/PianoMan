import asyncio
import json
from pathlib import Path

import pytest

from app.catalog import PIECES_DIR, listing, load_catalog, read_progress, recommend
from app.hub import Hub
from app.songs import SongStore

FIXTURE = (Path(__file__).parent / "fixtures" / "ode_to_joy.musicxml").read_bytes()

FIXTURE = (Path(__file__).parent / "fixtures" / "ode_to_joy.musicxml").read_bytes()


@pytest.fixture(scope="module")
def catalog():
    return load_catalog()


def test_every_piece_file_loads(catalog):
    stems = {p.stem for p in PIECES_DIR.glob("*.txt")}
    assert {f"piece-{s}" for s in stems} <= set(catalog)


def test_entries_have_levels_in_range(catalog):
    assert all(1 <= e.level <= 5 for e in catalog.values())


def test_difficulty_orders_drills_below_classics(catalog):
    assert catalog["ex-five-C-rh"].level == 1
    assert catalog["piece-sonata-ksiezycowa"].level > catalog["piece-oda-do-radosci"].level


def test_broken_piece_is_skipped(tmp_path):
    (tmp_path / "bad.txt").write_text("title: Bad\ntime: 4/4\nRH: c4/4")
    assert "piece-bad" not in load_catalog(tmp_path)


def _history(path, *entries):
    path.write_text("\n".join(e if isinstance(e, str) else json.dumps(e) for e in entries))
    return path


def test_read_progress_counts_only_full_runs_as_best(tmp_path):
    path = _history(tmp_path / "history.jsonl",
                    {"song_id": "a", "score": 100, "range": [0, 1], "hands": "both", "at": "1"},
                    {"song_id": "a", "score": 95, "range": [0, 7], "hands": "right", "at": "2"},
                    {"song_id": "a", "score": 70, "range": [0, 7], "hands": "both", "at": "3"})
    assert read_progress(path, {"a": (8, "both")}) == {"a": {"best": 70, "best_any": 100, "passes": 3, "last": "3"}}


def test_read_progress_skips_malformed_lines(tmp_path):
    path = _history(tmp_path / "history.jsonl", "not json", "null", {"song_id": "a", "score": None},
                    {"song_id": "a", "score": 50, "range": [0, 0], "at": "1"})
    assert read_progress(path, {"a": (1, "rh")})["a"] == {"best": 50, "best_any": 50, "passes": 1, "last": "1"}


def _item(id, level, group, best=0, passes=0, category="Klasyka"):
    return {"id": id, "level": level, "group": group, "category": category,
            "progress": {"best": best, "passes": passes} if passes else None}


def test_recommend_moves_one_level_above_mastered():
    items = [
        _item("easy", 1, "A", best=95, passes=3),
        _item("next", 2, "B"),
        _item("far", 4, "C"),
    ]
    assert recommend(items) == ["next"]


def test_recommend_prefers_started_pieces_and_one_per_group():
    items = [
        _item("x1", 2, "A"),
        _item("x2", 2, "A"),
        _item("started", 1, "B", best=40, passes=1),
    ]
    assert recommend(items) == ["started", "x1"]


def test_store_imports_catalog_entry_once(tmp_path, catalog):
    store = SongStore(tmp_path)
    entry = catalog["piece-menuet-g"]
    first = store.add_catalog(entry)
    second = store.add_catalog(entry)
    assert first["id"] == second["id"]
    assert first["catalog_id"] == "piece-menuet-g" and first["level"] == entry.level
    assert len(store.songs) == 1


def test_listing_separates_uploads_and_links_progress(tmp_path, catalog):
    store = SongStore(tmp_path / "songs")
    upload = store.add(FIXTURE, "oda.musicxml")
    imported = store.add_catalog(catalog["piece-menuet-g"])
    history = _history(tmp_path / "history.jsonl",
                       {"song_id": imported["id"], "score": 70, "range": [0, imported["measures"] - 1],
                        "hands": "both", "at": "x"})

    data = listing(catalog, store, history)
    by_id = {i["id"]: i for i in data["items"]}
    assert by_id[upload["id"]]["category"] == "Moje" and by_id[upload["id"]]["level"]
    assert by_id["piece-menuet-g"]["progress"]["best"] == 70
    ids = [i["id"] for i in data["items"]]
    assert ids.count(imported["id"]) == 1 and by_id[imported["id"]]["kind"] == "catalog"  # not also under "Moje"


def test_catalog_progress_survives_deleting_the_copy(tmp_path, catalog):
    store = SongStore(tmp_path / "songs")
    imported = store.add_catalog(catalog["piece-menuet-g"])
    history = _history(tmp_path / "history.jsonl", {"song_id": imported["id"], "score": 40, "at": "x"})
    store.delete(imported["id"])
    by_id = {i["id"]: i for i in listing(catalog, store, history)["items"]}
    assert by_id["piece-menuet-g"]["progress"]["passes"] == 1


def test_open_catalog_selects_song_and_sets_metronome(tmp_path, catalog):
    hub = Hub(SongStore(tmp_path / "songs"), catalog)
    asyncio.run(hub.on_browser_command({"type": "open_catalog", "id": "piece-dla-elizy"}))
    entry = catalog["piece-dla-elizy"]
    assert hub.store.get(hub.song_id)["catalog_id"] == entry.id
    assert hub.metronome["beats"] == 3 and hub.metronome["bpm"] == entry.tempo * 2  # counted in eighths


def test_choosing_another_song_sets_its_tempo(tmp_path, catalog):
    hub = Hub(SongStore(tmp_path / "songs"), catalog)
    for piece in ("piece-dla-elizy", "piece-menuet-g"):
        asyncio.run(hub.on_browser_command({"type": "open_catalog", "id": piece}))

    asyncio.run(hub.on_browser_command({"type": "select_song", "id": "piece-dla-elizy"}))

    entry = catalog["piece-dla-elizy"]
    assert hub.metronome["beats"] == 3 and hub.metronome["bpm"] == entry.tempo * 2


def test_song_without_a_tempo_keeps_the_metronome_tempo(tmp_path, catalog):
    hub = Hub(SongStore(tmp_path / "songs"), catalog)
    song = hub.store.add(FIXTURE.replace(b"<per-minute>90</per-minute>", b"").replace(b' tempo="90"', b""), "Oda.musicxml")
    hub.metronome["bpm"] = 77

    asyncio.run(hub.on_browser_command({"type": "select_song", "id": song["id"]}))

    assert hub.store.get(song["id"])["tempo"] is None and hub.metronome["bpm"] == 77


def test_open_unknown_catalog_entry_is_rejected(tmp_path):
    with pytest.raises(ValueError):
        asyncio.run(Hub(SongStore(tmp_path), {}).on_browser_command({"type": "open_catalog", "id": "nope"}))


def _midi(name):
    step = {"c": 0, "d": 2, "e": 4, "f": 5, "g": 7, "a": 9, "b": 11}[name[0]]
    return 12 * (int(name[-1]) + 1) + step + name[1:-1].count("#") - name[1:-1].count("b")


def test_jazz_ii_v_i_voicings_move_by_step():
    """Hand-spelled voicings: every voice moves at most a whole tone from chord to chord."""
    from app.exercises import TWO_FIVE_ONE
    for key, (*_, low3, low7, rootless) in TWO_FIVE_ONE.items():
        for voicings in (low3, low7, rootless):
            chords = [[_midi(n) for n in v.split()] for v in voicings]
            for a, b in zip(chords, chords[1:]):
                assert max(abs(x - y) for x, y in zip(a, b)) <= 2, (key, voicings)


def test_jazz_drills_are_in_the_catalog():
    jazz = [e for e in load_catalog().values() if e.group == "Akordy jazzowe"]
    assert len(jazz) == 12 and all(e.level for e in jazz)
