"""Minimal MusicXML reading: unpack .mxl and pull out the metadata the app needs."""
import io
import xml.etree.ElementTree as ET
import zipfile
import zlib

MAX_UNPACKED_BYTES = 100 * 1024 * 1024


class ScoreError(ValueError):
    pass


def unpack(data: bytes) -> bytes:
    """Return plain MusicXML bytes from either an .mxl (zip) or an uncompressed file."""
    if not data.startswith(b"PK"):
        return data
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            path = _mxl_root_path(zf)
            if zf.getinfo(path).file_size > MAX_UNPACKED_BYTES:  # guards against zip bombs
                raise ScoreError("score inside the .mxl is too large")
            return zf.read(path)
    except (zipfile.BadZipFile, zipfile.LargeZipFile, KeyError, zlib.error, RuntimeError, NotImplementedError) as exc:
        raise ScoreError(f"broken .mxl file: {exc}") from exc


def _mxl_root_path(zf):
    """The container.xml names the main score; fall back to the first non-META xml file."""
    try:
        container = ET.fromstring(zf.read("META-INF/container.xml"))
        rootfile = container.find(".//{*}rootfile")
        if rootfile is not None and rootfile.get("full-path"):
            return rootfile.get("full-path")
    except (KeyError, ET.ParseError):
        pass
    for name in zf.namelist():
        if name.lower().endswith((".xml", ".musicxml")) and not name.startswith("META-INF/"):
            return name
    raise ScoreError("no MusicXML file inside the .mxl archive")


def _text(root, path):
    el = root.find(path)
    return el.text.strip() if el is not None and el.text and el.text.strip() else None


def _first_tempo(root):
    sound = root.find(".//sound[@tempo]")
    if sound is not None:
        try:
            return float(sound.get("tempo"))
        except ValueError:
            pass
    per_minute = _text(root, ".//metronome/per-minute")
    try:
        return float(per_minute) if per_minute else None
    except ValueError:
        return None


def parse_meta(xml: bytes, fallback_title: str) -> dict:
    """Title, composer, first time signature, first tempo (quarter notes/min) and measure count."""
    try:
        root = ET.fromstring(xml)
    except ET.ParseError as exc:
        raise ScoreError(f"not valid XML: {exc}") from exc
    if root.tag != "score-partwise":
        raise ScoreError(f"unsupported score type <{root.tag}>, expected <score-partwise>")
    first_part = root.find("part")
    if first_part is None:
        raise ScoreError("the score has no parts")
    beats = _text(root, ".//time/beats")
    beat_type = _text(root, ".//time/beat-type")
    composer = None
    for creator in root.findall("identification/creator"):
        if creator.get("type") == "composer" and creator.text:
            composer = creator.text.strip()
    return {
        "title": _text(root, "work/work-title") or _text(root, "movement-title") or fallback_title,
        "composer": composer,
        "beats": max(1, int(beats)) if beats and beats.isdigit() else 4,
        "beat_type": max(1, int(beat_type)) if beat_type and beat_type.isdigit() else 4,
        "tempo": _first_tempo(root),
        "measures": len(first_part.findall("measure")),
    }
