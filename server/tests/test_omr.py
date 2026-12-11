import asyncio
import importlib
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from app import omr
from app.songs import SongStore

FIXTURE = (Path(__file__).parent / "fixtures" / "ode_to_joy.musicxml").read_bytes()


@pytest.mark.parametrize("data, name", [
    (b"%PDF-1.7 ...", "scan.bin"),
    (b"\x89PNG\r\n", "photo"),
    (b"\xff\xd8\xff\xe0", "IMG_1234"),
    (b"anything", "Nuty.PDF"),
])
def test_pdfs_and_pictures_go_to_recognition(data, name):
    assert omr.is_scan(data, name)


def test_musicxml_is_not_a_scan():
    assert not omr.is_scan(FIXTURE, "ode.musicxml")


@pytest.mark.parametrize("data, name", [
    (b"\x00\x00\x00\x18ftypheic", "IMG_0001.HEIC"),
    (b"RIFF\x00\x00\x00\x00WEBP", "photo"),
])
def test_unreadable_picture_formats_are_refused(data, name):
    with pytest.raises(omr.OmrError, match="unsupported picture format"):
        omr.is_scan(data, name)


def test_scan_without_suffix_gets_one_from_its_content():
    assert omr.scan_name(b"\xff\xd8\xff\xe0", "IMG_1234") == "IMG_1234.jpg"


class _FakeOmr(BaseHTTPRequestHandler):
    reply = (200, b"mxl-bytes")

    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        _FakeOmr.seen = self.path
        status, body = _FakeOmr.reply
        self.send_response(status)
        self.send_header("X-Movements", "2")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args):
        pass


@pytest.fixture
def fake_omr():
    server = HTTPServer(("127.0.0.1", 0), _FakeOmr)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()


def test_recognise_returns_the_service_answer(fake_omr):
    _FakeOmr.reply = (200, b"mxl-bytes")
    assert asyncio.run(omr.recognise(b"%PDF", "Menuet G.pdf", fake_omr)) == (b"mxl-bytes", 2)
    assert _FakeOmr.seen == "/recognize?name=Menuet%20G.pdf"


def test_recognise_passes_on_the_service_error(fake_omr):
    _FakeOmr.reply = (422, json.dumps({"error": "no music was recognised in this file"}).encode())
    with pytest.raises(omr.OmrError, match="no music was recognised"):
        asyncio.run(omr.recognise(b"%PDF", "x.pdf", fake_omr))


def test_recognise_reports_unreachable_service():
    with pytest.raises(omr.OmrError, match="not reachable"):
        asyncio.run(omr.recognise(b"%PDF", "x.pdf", "http://127.0.0.1:9"))


def test_omr_upload_takes_title_from_file_name_and_drops_odd_tempo(tmp_path):
    garbled = FIXTURE.replace("Oda do radości".encode(), b"Oda do rados'ci").replace(b'tempo="90"', b'tempo="9"')
    song = SongStore(tmp_path).add(garbled, "Oda do radości.pdf", source="omr")
    assert (song["title"], song["tempo"], song["source"]) == ("Oda do radości", None, "omr")


def test_upload_endpoint_sends_pdfs_to_recognition(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    monkeypatch.setenv("SONGS_DIR", str(tmp_path / "songs"))
    main = importlib.reload(importlib.import_module("app.main"))
    calls = []

    async def fake_recognise(data, filename):
        calls.append((data, filename))
        return FIXTURE, 2

    monkeypatch.setattr(main, "recognise", fake_recognise)
    response = TestClient(main.app).post("/api/songs?filename=Oda.pdf", content=b"%PDF-1.7 fake")
    assert response.status_code == 200
    assert (response.json()["source"], response.json()["movements"]) == ("omr", 2)
    assert calls == [(b"%PDF-1.7 fake", "Oda.pdf")]
