import asyncio
import importlib
import io
import zipfile
from pathlib import Path

import pytest

from app.batch import MAX_FILES, is_batch, new_job, open_batch, run_job
from app.musicxml import ScoreError
from app.songs import Duplicate

FIXTURE = (Path(__file__).parent / "fixtures" / "ode_to_joy.musicxml").read_bytes()


def make_zip(files):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, content in files.items():
            zf.writestr(name, content)
    return buf.getvalue()


def test_only_zip_files_are_batches():
    assert is_batch("Nuty.ZIP") and not is_batch("oda.mxl")


def test_entries_skip_other_files_and_mac_metadata():
    data = make_zip({
        "b/Oda.musicxml": FIXTURE, "a/Skan.pdf": b"%PDF", "notes.txt": b"x",
        "__MACOSX/a/._Skan.pdf": b"junk", ".DS_Store": b"junk", "folder/": b"",
    })
    with open_batch(data) as entries:
        assert [(name, read()[:4]) for name, read in entries] == [("Skan.pdf", b"%PDF"), ("Oda.musicxml", FIXTURE[:4])]


def test_windows_backslash_paths_are_split():
    with open_batch(make_zip({"Nuty\\Oda.musicxml": FIXTURE, "Nuty\\.hidden.xml": b"x"})) as entries:
        assert [name for name, _ in entries] == ["Oda.musicxml"]


@pytest.mark.parametrize("data, message", [
    (make_zip({"readme.txt": b"x"}), "no scores"),
    (make_zip({f"{i}.xml": b"x" for i in range(MAX_FILES + 1)}), "too many files"),
    (b"PK\x03\x04 not really a zip", "broken zip"),
])
def test_bad_archives_are_refused(data, message):
    with pytest.raises(ValueError, match=message):
        with open_batch(data):
            pass


def run(job, data, import_one):
    seen = []

    async def notify(job, song):
        seen.append([f["status"] for f in job["files"]])

    asyncio.run(run_job(job, data, import_one, notify))
    return seen


def test_new_job_lists_every_file_as_waiting():
    job = new_job(make_zip({"b.xml": b"b", "a.xml": b"a"}))
    assert [(f["file"], f["status"]) for f in job["files"]] == [("a.xml", "waiting"), ("b.xml", "waiting")]
    assert not job["done"]


def test_job_reports_each_file_as_added_skipped_or_failed():
    data = make_zip({"a.xml": b"a", "b.xml": b"b", "c.xml": b"c"})
    job = new_job(data)

    async def import_one(content, name):
        if content == b"a":
            return {"id": "s1", "title": "A", "source": "upload"}, None
        if content == b"b":
            raise Duplicate({"id": "s0", "title": "B"})
        raise ScoreError("not a score")

    seen = run(job, data, import_one)

    assert job["done"] and seen[0] == ["working", "waiting", "waiting"]
    assert [(f["status"], f.get("id"), f.get("error")) for f in job["files"]] == [
        ("added", "s1", None), ("skipped", "s0", None), ("failed", None, "not a score")]


def test_unexpected_error_fails_only_that_file():
    data = make_zip({"a.xml": b"a", "b.xml": b"b"})
    job = new_job(data)

    async def import_one(content, name):
        if content == b"a":
            raise RuntimeError("boom")
        return {"id": "s1", "title": "B"}, None

    run(job, data, import_one)

    assert [(f["status"], f.get("error")) for f in job["files"]] == [("failed", "import failed"), ("added", None)]


@pytest.fixture
def main(tmp_path, monkeypatch):
    monkeypatch.setenv("SONGS_DIR", str(tmp_path / "songs"))
    return importlib.reload(importlib.import_module("app.main"))


def test_zip_upload_answers_with_the_file_list(main):
    from fastapi.testclient import TestClient
    data = make_zip({"Oda.musicxml": FIXTURE, "zepsute.xml": b"<not-a-score/>"})

    body = TestClient(main.app).post("/api/songs?filename=paczka.zip", content=data).json()

    assert body["batch"] is True and body["id"]
    assert [f["file"] for f in body["files"]] == ["Oda.musicxml", "zepsute.xml"]


def test_zip_upload_imports_in_the_background(main):
    data = make_zip({"Oda.musicxml": FIXTURE, "Oda_kopia.musicxml": FIXTURE, "zepsute.xml": b"<not-a-score/>"})

    async def upload():
        await main._start_batch(data)
        await main.hub.batch_task

    asyncio.run(upload())

    assert [(f["file"], f["status"]) for f in main.hub.batch["files"]] == [
        ("Oda.musicxml", "added"), ("Oda_kopia.musicxml", "skipped"), ("zepsute.xml", "failed")]


def test_failed_notification_does_not_stop_the_import():
    data = make_zip({"a.xml": b"a", "b.xml": b"b"})
    job = new_job(data)

    async def import_one(content, name):
        return {"id": name, "title": name}, None

    async def notify(job, song):
        raise RuntimeError("browser gone")

    asyncio.run(run_job(job, data, import_one, notify))

    assert [f["status"] for f in job["files"]] == ["added", "added"]


def test_second_zip_waits_for_the_first(main):
    from fastapi.testclient import TestClient
    main.hub.batch = {"id": "x", "files": [], "done": False}

    response = TestClient(main.app).post("/api/songs?filename=paczka.zip", content=make_zip({"a.xml": FIXTURE}))

    assert response.status_code == 409


def test_identical_upload_returns_the_existing_song(main):
    from fastapi.testclient import TestClient
    client = TestClient(main.app)
    first = client.post("/api/songs?filename=Oda.musicxml", content=FIXTURE).json()

    again = client.post("/api/songs?filename=Inna_nazwa.musicxml", content=FIXTURE).json()

    assert again["duplicate"] is True and again["id"] == first["id"]
    assert len(main.store.songs) == 1


def test_favorite_endpoint_stars_known_songs_only(main):
    from fastapi.testclient import TestClient
    client = TestClient(main.app)
    piece = next(iter(main.hub.catalog))

    starred = client.put(f"/api/favorites/{piece}", json={"favorite": True})
    unknown = client.put("/api/favorites/nope", json={"favorite": True})

    assert starred.json() == {"id": piece, "favorite": True} and unknown.status_code == 404
    assert {i["id"] for i in client.get("/api/catalog").json()["items"] if i["favorite"]} == {piece}
