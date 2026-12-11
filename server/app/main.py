import asyncio
import json
import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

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

    MusicXML is stored directly; a PDF or a picture is first read by the OMR service.
    """
    if int(request.headers.get("content-length") or 0) > MAX_SCAN_BYTES:
        raise HTTPException(413, "file too large")
    data = bytearray()
    async for chunk in request.stream():
        data += chunk
        if len(data) > MAX_SCAN_BYTES:
            raise HTTPException(413, "file too large")
    data = bytes(data)
    movements = None
    try:
        if is_scan(data, filename):
            mxl, movements = await recognise(data, filename)
            song = store.add(mxl, filename, source="omr")
        else:
            song = store.add(data, filename)
    except (ScoreError, ValueError) as exc:
        raise HTTPException(413 if str(exc) == "file too large" else 400, str(exc)) from exc
    await hub.songs_changed()
    return {**song, "movements": movements}  # a PDF may hold several pieces; only the first is kept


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
