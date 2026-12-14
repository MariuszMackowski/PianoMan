"""Uploading many scores at once: a .zip whose files each become a song."""
import io
import logging
import secrets
import zipfile
import zlib
from contextlib import contextmanager
from functools import partial
from pathlib import PurePosixPath

from .musicxml import ScoreError
from .omr import MAX_SCAN_BYTES, SCAN_SUFFIXES
from .songs import Duplicate

log = logging.getLogger("pianoman.batch")

# The import runs in the background and skips files already in the library, so a big zip (or
# re-uploading one cut short by a restart) is fine; these only guard against runaway archives.
MAX_ZIP_BYTES = 500 * 1024 * 1024
MAX_FILES = 1000
SCORE_SUFFIXES = {".musicxml", ".xml", ".mxl"} | SCAN_SUFFIXES
ZIP_ERRORS = (zipfile.BadZipFile, zipfile.LargeZipFile, zlib.error, RuntimeError, NotImplementedError, EOFError)


def is_batch(filename: str) -> bool:
    """Only a .zip is a batch; an .mxl is also a zip archive but holds a single score."""
    return filename.lower().endswith(".zip")


def _path(info):
    return PurePosixPath(info.filename.replace("\\", "/"))  # some Windows tools store backslashes


def _wanted(info):
    path = _path(info)
    hidden = any(part.startswith(".") or part == "__MACOSX" for part in path.parts)  # macOS and dot files
    return not info.is_dir() and not hidden and path.suffix.lower() in SCORE_SUFFIXES


def _read(zf, info):
    """One file's bytes, with the same size limit as a single upload; raises ValueError."""
    if info.file_size > MAX_SCAN_BYTES:
        raise ValueError("file too large")
    try:
        with zf.open(info) as f:
            content = f.read(MAX_SCAN_BYTES + 1)  # the size in the header can lie
    except ZIP_ERRORS as exc:
        raise ValueError("broken zip file") from exc
    if len(content) > MAX_SCAN_BYTES:
        raise ValueError("file too large")
    return content


@contextmanager
def open_batch(data: bytes):
    """Yield [(file name, read)] for the scores in the archive, in name order.

    ``read()`` unpacks one file only when it is needed, so a big archive is never held
    in memory unpacked. Raises ValueError when the archive is broken, empty or too long.
    """
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except ZIP_ERRORS as exc:
        raise ValueError("broken zip file") from exc
    with zf:
        infos = sorted((i for i in zf.infolist() if _wanted(i)), key=lambda i: i.filename.lower())
        if not infos:
            raise ValueError("no scores in the zip")
        if len(infos) > MAX_FILES:
            raise ValueError(f"too many files in the zip (at most {MAX_FILES})")
        yield [(_path(i).name, partial(_read, zf, i)) for i in infos]


def new_job(data: bytes):
    """Check the archive and describe the import to come: every file starts as "waiting".

    Raises ValueError for an archive that cannot be imported at all.
    """
    with open_batch(data) as entries:
        files = [{"file": name, "status": "waiting"} for name, _ in entries]
    return {"id": secrets.token_hex(4), "files": files, "done": False}


async def run_job(job, data, import_one, notify):
    """Import the files one by one, updating ``job`` and calling ``notify(job, added_song)`` on each change.

    ``import_one(bytes, name)`` returns (song, extra) or raises Duplicate / ScoreError / ValueError.
    One file failing, or one failed notification, never stops the rest.
    """
    async def report(song=None):
        try:
            await notify(job, song)
        except Exception:
            log.exception("Reporting zip import progress failed")

    try:
        with open_batch(data) as entries:
            for (name, read), entry in zip(entries, job["files"]):
                entry["status"] = "working"
                await report()
                song = None
                try:
                    song, _ = await import_one(read(), name)
                    entry.update(status="added", id=song["id"], title=song["title"], source=song.get("source"))
                except Duplicate as exc:
                    entry.update(status="skipped", id=exc.song["id"], title=exc.song["title"])
                except (ScoreError, ValueError) as exc:
                    entry.update(status="failed", error=str(exc))
                except Exception:
                    log.exception("Importing %s from a zip failed", name)
                    entry.update(status="failed", error="import failed")
                await report(song)
    finally:
        job["done"] = True
        for entry in job["files"]:  # anything left after an unexpected stop
            if entry["status"] in ("waiting", "working"):
                entry.update(status="failed", error="import failed")
        await report()
