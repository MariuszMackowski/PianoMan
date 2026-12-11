import importlib

from fastapi.testclient import TestClient


def test_page_links_its_files_with_a_content_version(tmp_path, monkeypatch):
    monkeypatch.setenv("SONGS_DIR", str(tmp_path / "songs"))
    main = importlib.reload(importlib.import_module("app.main"))

    response = TestClient(main.app).get("/")

    assert response.headers["cache-control"] == "no-cache"
    assert '"app.js?v=' in response.text and '"style.css?v=' in response.text
