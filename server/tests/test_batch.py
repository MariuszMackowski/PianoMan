import importlib
import io
import zipfile
from pathlib import Path

import pytest

from app.batch import MAX_FILES, is_batch, open_batch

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


def test_zip_upload_adds_good_scores_and_lists_failures(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    monkeypatch.setenv("SONGS_DIR", str(tmp_path / "songs"))
    main = importlib.reload(importlib.import_module("app.main"))
    data = make_zip({"Oda.musicxml": FIXTURE, "zepsute.xml": b"<not-a-score/>"})

    response = TestClient(main.app).post("/api/songs?filename=paczka.zip", content=data)

    body = response.json()
    assert response.status_code == 200 and body["batch"] is True
    assert [s["title"] for s in body["added"]] == ["Oda do radości"]
    assert [f["file"] for f in body["failed"]] == ["zepsute.xml"]
