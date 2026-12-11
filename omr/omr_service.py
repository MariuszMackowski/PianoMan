"""Optical music recognition service: POST a PDF or an image of sheet music, get MusicXML back.

    POST /recognize?name=<file name>   body: the file   ->  200 .mxl (compressed MusicXML)
                                                          422 {"error": ...} if nothing was read
    GET  /health                                       ->  200 "ok"

Audiveris does the recognition. Only one file is processed at a time: it needs a lot of
memory, and a home server has one user.
"""
import json
import logging
import os
import re
import subprocess
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

AUDIVERIS = "/opt/audiveris/bin/Audiveris"
PORT = int(os.environ.get("OMR_PORT", "8080"))
# One budget per request (waiting for an earlier file, both Audiveris passes); the server
# waits a minute longer, so it always gets an answer instead of a dropped connection.
BUDGET_SECONDS = int(os.environ.get("OMR_BUDGET", "600"))
MAX_BYTES = 60 * 1024 * 1024
SUFFIXES = {".pdf", ".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp"}

log = logging.getLogger("omr")
busy = threading.Lock()


class RecognitionError(Exception):
    pass


def safe_stem(name):
    """Audiveris names the score after the input file, so keep the user's file name, made safe."""
    stem = re.sub(r"[^\w\- ]+", "", Path(name).stem).strip()[:60]
    return stem or "score"


def _audiveris(inputs, out_dir, deadline):
    cmd = [AUDIVERIS, "-batch", "-export", "-output", str(out_dir), "--", *map(str, inputs)]
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise RecognitionError("recognition took too long")
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=remaining)
    except subprocess.TimeoutExpired as exc:
        raise RecognitionError("recognition took too long") from exc
    return result.stdout + result.stderr


def recognise(data, name, deadline):
    """Return the MusicXML (.mxl) bytes of the first movement found in the file."""
    suffix = Path(name).suffix.lower()
    if suffix not in SUFFIXES:
        raise RecognitionError(f"unsupported file type {suffix or '(none)'}")
    with tempfile.TemporaryDirectory() as tmp:
        stem = safe_stem(name)
        source, out = Path(tmp) / f"{stem}{suffix}", Path(tmp) / "out"
        source.write_bytes(data)
        output = _audiveris([source], out, deadline)
        if not list(out.rglob("*.mxl")) and (out / f"{stem}.omr").exists():
            # A page without music (cover, blank last page) makes the first run refuse to export;
            # by then that page is flagged invalid in the saved book, so a second run skips it.
            output = _audiveris([out / f"{stem}.omr"], out, deadline)
        movements = sorted(out.rglob("*.mxl"))
        if not movements:
            log.warning("Nothing recognised in %s:\n%s", name, output[-3000:])
            raise RecognitionError("no music was recognised in this file")
        return movements[0].read_bytes(), len(movements)


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/health":
            self._reply(200, b"ok", "text/plain")
        else:
            self._reply(404, b"not found", "text/plain")

    def do_POST(self):
        url = urlparse(self.path)
        if url.path != "/recognize":
            return self._reply(404, b"not found", "text/plain")
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            return self._error(400, "bad Content-Length")
        if not 0 < length <= MAX_BYTES:
            return self._error(413, "file is empty or too large")
        name = parse_qs(url.query).get("name", ["score.pdf"])[0]
        data = self.rfile.read(length)
        deadline = time.monotonic() + BUDGET_SECONDS
        if not busy.acquire(timeout=BUDGET_SECONDS / 2):
            return self._error(503, "the recognition service is busy")
        try:
            mxl, movements = recognise(data, name, deadline)
        except RecognitionError as exc:
            return self._error(422, str(exc))
        except Exception:  # keep answering: the server would only see a dropped connection
            log.exception("Recognition of %s failed", name)
            return self._error(500, "recognition failed")
        finally:
            busy.release()
        log.info("Recognised %s (%d movement(s))", name, movements)
        self._reply(200, mxl, "application/vnd.recordare.musicxml", {"X-Movements": str(movements)})

    def _error(self, status, message):
        self._reply(status, json.dumps({"error": message}).encode(), "application/json")

    def _reply(self, status, body, content_type, headers=None):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt, *args):
        log.info("%s %s", self.address_string(), fmt % args)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    log.info("OMR service on port %s", PORT)
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
