"""Client for the OMR service (omr/): turns a PDF or a picture of sheet music into MusicXML."""
import asyncio
import json
import os
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import quote

OMR_URL = os.environ.get("OMR_URL", "http://omr:8080")  # the service name in docker-compose
TIMEOUT_SECONDS = 660  # a minute longer than the service's own budget (OMR_BUDGET)
MAX_SCAN_BYTES = 60 * 1024 * 1024

MAGIC = {b"%PDF": ".pdf", b"\x89PNG": ".png", b"\xff\xd8\xff": ".jpg", b"II*\x00": ".tif",
         b"MM\x00*": ".tif", b"BM": ".bmp"}
SCAN_SUFFIXES = {".pdf", ".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp"}
# pictures a phone may offer that Audiveris cannot read
UNSUPPORTED_PICTURES = (b"GIF8", b"RIFF")
UNSUPPORTED_SUFFIXES = {".heic", ".heif", ".webp", ".gif", ".avif"}


class OmrError(ValueError):
    pass


def _magic_suffix(data):
    return next((suffix for magic, suffix in MAGIC.items() if data.startswith(magic)), None)


def is_scan(data: bytes, filename: str) -> bool:
    """PDFs and images go through recognition; anything else is treated as MusicXML.

    Raises OmrError for a picture format the recognition cannot read (HEIC, WebP, GIF).
    """
    suffix = Path(filename).suffix.lower()
    if suffix in UNSUPPORTED_SUFFIXES or data.startswith(UNSUPPORTED_PICTURES) or data[4:12] in (
            b"ftypheic", b"ftypheix", b"ftypmif1", b"ftypavif"):
        raise OmrError("unsupported picture format")
    return _magic_suffix(data) is not None or suffix in SCAN_SUFFIXES


def scan_name(data, filename):
    """The service picks its reader by suffix; trust the file's content over its name."""
    path = Path(filename)
    real = _magic_suffix(data)
    if real is None or path.suffix.lower() in SCAN_SUFFIXES:
        return path.name
    return path.name + real  # "IMG_1234" -> "IMG_1234.jpg"


def _recognise(data, filename, url):
    request = urllib.request.Request(
        f"{url.rstrip('/')}/recognize?name={quote(scan_name(data, filename))}", data=data, method="POST",
        headers={"Content-Type": "application/octet-stream"},
    )
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
            return response.read(), int(response.headers.get("X-Movements") or 1)
    except urllib.error.HTTPError as exc:
        try:
            message = json.loads(exc.read()).get("error")
        except ValueError:
            message = None
        raise OmrError(message or f"recognition failed (HTTP {exc.code})") from exc
    except TimeoutError as exc:
        raise OmrError("recognition took too long") from exc
    except (urllib.error.URLError, ConnectionError) as exc:
        if isinstance(getattr(exc, "reason", None), TimeoutError):
            raise OmrError("recognition took too long") from exc
        raise OmrError("the recognition service is not reachable") from exc


async def recognise(data: bytes, filename: str, url: str = None):
    """Return (.mxl bytes, number of movements found); raises OmrError (a ValueError)."""
    url = OMR_URL if url is None else url
    if not url:
        raise OmrError("PDF import is not set up on this server")
    return await asyncio.to_thread(_recognise, data, filename, url)
