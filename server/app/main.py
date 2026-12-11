import asyncio
import json
import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from .batch import MAX_ZIP_BYTES, is_batch, open_batch
from .catalog import listing, load_catalog
from .hub import Hub
from .musicxml import ScoreError
from .omr import MAX_SCAN_BYTES, is_scan, recognise
from .songs import SongStore

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
log = logging.getLogger("pianoman")

BRIDGE_PORT = int(os.environ.get("BRIDGE_PORT", "8765"))
STATIC_DIR = Path(__file__).resolve().parent.parent / "static"
SONGS_DIR = Path(os.environ.get("SONGS_DIR", "/data/songs"))

store = SongStore(SONGS_DIR)
hub = Hub(store, load_catalog())


@asynccontextmanager
async def lifespan(_app):
    server = await asyncio.start_server(hub.handle_bridge, "0.0.0.0", BRIDGE_PORT)
    log.info("Waiting for the bridge on port %s", BRIDGE_PORT)
    try:
        yield
    finally:
        server.close()


app = FastAPI(lifespan=lifespan)


@app.websocket("/ws")
async def browser_socket(ws: WebSocket):
    await ws.accept()
    hub.browsers.add(ws)
    await ws.send_text(json.dumps(hub.snapshot()))
    try:
        while True:
            try:
                await hub.on_browser_command(json.loads(await ws.receive_text()))
            except ValueError as exc:
                await ws.send_text(json.dumps({"type": "error", "message": str(exc)}))
    except WebSocketDisconnect:
        pass
    finally:
        hub.browsers.discard(ws)


@app.post("/api/songs")
async def upload_song(request: Request, filename: str):
    """Raw-body upload (the browser sends the file as-is) to avoid a multipart dependency.

    MusicXML is stored directly; a PDF or a picture is first read by the OMR service;
    a .zip adds every score inside it and reports the ones that failed.
    """
    limit = MAX_ZIP_BYTES if is_batch(filename) else MAX_SCAN_BYTES
    if int(request.headers.get("content-length") or 0) > limit:
        raise HTTPException(413, "file too large")
    data = bytearray()
    async for chunk in request.stream():
        data += chunk
        if len(data) > limit:
            raise HTTPException(413, "file too large")
    data = bytes(data)
    if is_batch(filename):
        return await _upload_batch(data, request)
    try:
        song, movements = await _import(data, filename)
    except (ScoreError, ValueError) as exc:
        raise HTTPException(413 if str(exc) == "file too large" else 400, str(exc)) from exc
    await hub.songs_changed()
    return {**song, "movements": movements}  # a PDF may hold several pieces; only the first is kept


async def _import(data, filename):
    """Store one score; returns (song, movements found by recognition or None)."""
    if is_scan(data, filename):
        mxl, movements = await recognise(data, filename)
        return store.add(mxl, filename, source="omr"), movements
    return store.add(data, filename), None


async def _upload_batch(data, request):
    """Import every score in a .zip; a file that fails is reported, not fatal to the rest."""
    added, failed = [], []
    try:
        with open_batch(data) as entries:
            for name, read in entries:  # one at a time: recognition handles one file at a time anyway
                if await request.is_disconnected():  # nobody would see the report; a retry would duplicate
                    log.info("Batch upload abandoned by the client after %d file(s)", len(added) + len(failed))
                    break
                try:
                    song, _ = await _import(read(), name)
                    added.append({"id": song["id"], "title": song["title"], "source": song.get("source")})
                except (ScoreError, ValueError) as exc:
                    failed.append({"file": name, "error": str(exc)})
                except Exception:
                    log.exception("Importing %s from a zip failed", name)
                    failed.append({"file": name, "error": "import failed"})
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    finally:
        if added:
            await hub.songs_changed()
    return {"batch": True, "added": added, "failed": failed}


@app.get("/api/catalog")
async def catalog():
    return listing(hub.catalog, store, hub.practice.history_path)


@app.get("/api/songs/{song_id}/score")
async def song_score(song_id: str):
    path = store.score_path(song_id)
    if not path or not path.exists():
        raise HTTPException(404, "no such song")
    return FileResponse(path, media_type="application/xml")


@app.delete("/api/songs/{song_id}")
async def delete_song(song_id: str):
    if not store.delete(song_id):
        raise HTTPException(404, "no such song")
    await hub.songs_changed()
    return {"ok": True}


BRIDGE_DIR = Path(os.environ.get("BRIDGE_DIR", "/bridge"))
if BRIDGE_DIR.is_dir():
    # lets the RPi download the bridge files with curl
    app.mount("/bridge", StaticFiles(directory=BRIDGE_DIR), name="bridge")
app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="static")
