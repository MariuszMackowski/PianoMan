import asyncio
import json
import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles

from .batch import MAX_ZIP_BYTES, is_batch, new_job, run_job
from .catalog import listing, load_catalog
from .hub import Hub
from .musicxml import ScoreError
from .omr import MAX_SCAN_BYTES, is_scan, recognise
from .songs import Duplicate, SongStore, file_digest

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
        if hub.batch_task and not hub.batch_task.done():
            hub.batch_task.cancel()  # a zip import must not hold up a reload or shutdown
        if hub.activity:
            try:
                hub.activity.flush()  # the last few seconds of practice since the periodic save
            except OSError:
                log.exception("Saving practice time at shutdown failed")


app = FastAPI(lifespan=lifespan)


@app.websocket("/ws")
async def browser_socket(ws: WebSocket):
    await ws.accept()
    hub.browsers.add(ws)
    await ws.send_text(json.dumps(hub.snapshot()))
    try:
        while True:
            try:
                reply = await hub.on_browser_command(json.loads(await ws.receive_text()))
                if reply:
                    await ws.send_text(json.dumps(reply))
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
        return await _start_batch(data)
    try:
        song, movements = await _import(data, filename)
    except Duplicate as exc:
        return {**exc.song, "duplicate": True}
    except (ScoreError, ValueError) as exc:
        raise HTTPException(413 if str(exc) == "file too large" else 400, str(exc)) from exc
    await hub.songs_changed()
    return {**song, "movements": movements}  # a PDF may hold several pieces; only the first is kept


async def _import(data, filename):
    """Store one score; returns (song, movements found by recognition or None).

    Raises Duplicate, before any recognition work, when these exact bytes were uploaded before.
    """
    digest = file_digest(data)
    _refuse_duplicate(digest)
    if is_scan(data, filename):
        mxl, movements = await recognise(data, filename)
        _refuse_duplicate(digest)  # the same file may have been added while this one was recognised
        return store.add(mxl, filename, source="omr", digest=digest), movements
    return store.add(data, filename, digest=digest), None


def _refuse_duplicate(digest):
    existing = store.find_by_digest(digest)
    if existing:
        raise Duplicate(existing)


async def _start_batch(data):
    """Import a .zip in the background; browsers follow it through "batch" messages."""
    if hub.batch and not hub.batch["done"]:
        raise HTTPException(409, "another zip is being imported")
    try:
        job = new_job(data)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    hub.batch = job
    hub.batch_task = asyncio.create_task(run_job(job, data, _import, _batch_changed))
    await _batch_changed(job, None)
    return {"batch": True, **job}


async def _batch_changed(job, added_song):
    if added_song:
        await hub.songs_changed()  # song lists and the catalog pick it up straight away
    await hub.broadcast({"type": "batch", "batch": job})


@app.get("/api/catalog")
async def catalog():
    return listing(hub.catalog, store, hub.practice.history_path)


@app.get("/api/progress")
async def progress():
    return hub.activity.summary()


@app.put("/api/goals")
async def set_goals(request: Request):
    try:
        return hub.activity.set_goals(await request.json())
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.put("/api/favorites/{item_id}")
async def set_favorite(item_id: str, request: Request):
    """Star or unstar a catalog piece or an upload: body {"favorite": true|false}."""
    if item_id not in hub.catalog and item_id not in {s["id"] for s in store.uploads()}:
        raise HTTPException(404, "no such song")
    try:
        favorite = (await request.json())["favorite"]
    except (ValueError, TypeError, KeyError) as exc:
        raise HTTPException(400, 'expected {"favorite": true|false}') from exc
    if not isinstance(favorite, bool):
        raise HTTPException(400, 'expected {"favorite": true|false}')
    store.set_favorite(item_id, favorite)
    return {"id": item_id, "favorite": item_id in store.favorites}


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
VERSIONED_ASSETS = ("style.css", "app.js")


@app.get("/", response_class=HTMLResponse)
@app.get("/index.html", response_class=HTMLResponse)
async def index_page():
    """The page with "app.js?v=<content hash>": an iPhone home-screen app keeps its own cache,
    which no reload clears, so a changed file must get a new address."""
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    for name in VERSIONED_ASSETS:
        version = file_digest((STATIC_DIR / name).read_bytes())[:10]
        html = html.replace(f'"{name}"', f'"{name}?v={version}"')
    return HTMLResponse(html, headers={"Cache-Control": "no-cache"})


class FreshStaticFiles(StaticFiles):
    """The page's own files change with every update: make browsers revalidate them
    (a cheap ETag check) instead of running yesterday's app.js after a reload."""

    def file_response(self, *args, **kwargs):
        response = super().file_response(*args, **kwargs)
        response.headers["Cache-Control"] = "no-cache"
        return response


app.mount("/", FreshStaticFiles(directory=STATIC_DIR, html=True), name="static")
