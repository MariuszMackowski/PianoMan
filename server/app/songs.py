"""Song library on disk: one plain MusicXML file per song plus a JSON index."""
import hashlib
import json
import re
import secrets
from pathlib import Path

from .difficulty import level
from .musicxml import parse_meta, unpack
from .score import parse_score

MAX_UPLOAD_BYTES = 20 * 1024 * 1024


class Duplicate(Exception):
    """The exact same file is already in the library."""

    def __init__(self, song):
        super().__init__(song["title"])
        self.song = song


class SongStore:
    def __init__(self, directory: Path):
        self.dir = directory
        self.dir.mkdir(parents=True, exist_ok=True)
        self.index_path = self.dir / "songs.json"
        self.favorites_path = self.dir / "favorites.json"
        self.songs = self._load_index()
        self.favorites = self._load_favorites()
        self._tidy_file_name_titles()
        self._fill_in_digests()

    def _load_index(self):
        if self.index_path.exists():
            return json.loads(self.index_path.read_text())
        return {}

    def _fill_in_digests(self):
        """Songs uploaded before duplicates were detected: a plain MusicXML upload is stored
        byte for byte, so its digest can still be taken. Unpacked .mxl files and recognised
        PDFs no longer have their original bytes and stay without one (as does the rare .xml
        that really was a packed .mxl: its digest won't match, so it just isn't caught)."""
        changed = False
        for song in self.songs.values():
            if "sha256" in song or song.get("catalog_id") or song.get("source") == "omr":
                continue
            path = self.score_path(song["id"])
            plain = Path(song.get("filename") or "").suffix.lower() in (".xml", ".musicxml")
            song["sha256"] = file_digest(path.read_bytes()) if plain and path.exists() else None
            changed = True
        if changed:
            self._save_index()

    def find_by_digest(self, digest):
        """The song uploaded from exactly these bytes, if any (catalog copies are never matched)."""
        return next((s for s in self.songs.values() if digest and s.get("sha256") == digest), None)

    def _tidy_file_name_titles(self):
        """Songs stored before titles were tidied still show the raw file name ("Song_Name")."""
        changed = False
        for song in self.songs.values():
            raw = _strip_extension(song.get("filename") or "")
            if "_" in song.get("title", "") and song["title"] == raw:
                song["title"] = title_from_filename(song["filename"])
                changed = True
        if changed:
            self._save_index()

    def _load_favorites(self):
        """Ids of catalog pieces and uploads the user starred."""
        try:
            ids = json.loads(self.favorites_path.read_text())
        except (OSError, ValueError):
            return set()
        return {i for i in ids if isinstance(i, str)} if isinstance(ids, list) else set()

    def set_favorite(self, item_id, on):
        (self.favorites.add if on else self.favorites.discard)(item_id)
        tmp = self.favorites_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(sorted(self.favorites)))
        tmp.replace(self.favorites_path)

    def _save_index(self):
        tmp = self.index_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.songs, indent=2, ensure_ascii=False))
        tmp.replace(self.index_path)

    def list(self):
        return sorted(self.songs.values(), key=lambda s: s["title"].lower())

    def get(self, song_id):
        return self.songs.get(song_id)

    def score_path(self, song_id):
        if song_id not in self.songs:
            return None
        return self.dir / f"{song_id}.musicxml"

    def add(self, data: bytes, filename: str, source="upload", digest=None):
        """Store an uploaded .musicxml/.xml/.mxl file; raises ScoreError for unreadable files.

        ``source`` is "omr" when the MusicXML was recognised from a PDF or picture, and then
        ``digest`` is that of the uploaded PDF or picture rather than of the MusicXML.
        """
        if len(data) > MAX_UPLOAD_BYTES:
            raise ValueError("file too large")
        xml = unpack(data)
        stem = title_from_filename(filename)
        meta = parse_meta(xml, fallback_title=stem)
        if source == "omr":
            meta.update(_trust_omr_text(meta, stem))
        song_id = secrets.token_hex(4)
        self._write(song_id, xml, {"filename": Path(filename).name, "selection": None, "source": source,
                                   "sha256": digest or file_digest(data),
                                   "level": _level(xml, meta.get("tempo")), **meta})
        return self.songs[song_id]

    def add_catalog(self, entry):
        """Copy a catalog entry into the library once; later calls refresh it if the piece changed.

        The copy keeps the entry's id, so its practice history survives deleting and reopening it.
        """
        song = self.find_catalog(entry.id)
        song_id = entry.id
        path = self.dir / f"{song_id}.musicxml"
        if song and path.exists() and path.read_bytes() == entry.xml:
            return song
        meta = parse_meta(entry.xml, fallback_title=entry.title)
        selection = song.get("selection") if song else None
        if selection and selection["end"] >= meta["measures"]:
            selection = None
        self._write(song_id, entry.xml, {"filename": f"{entry.id}.musicxml", "catalog_id": entry.id,
                                         "selection": selection, "level": entry.level, **meta})
        return self.songs[song_id]

    def find_catalog(self, catalog_id):
        song = self.songs.get(catalog_id)
        return song if song and song.get("catalog_id") == catalog_id else None

    def uploads(self):
        """Songs the user uploaded (not copies of catalog entries), with a level computed if missing."""
        changed = False
        for song in self.songs.values():
            if song.get("catalog_id") or "level" in song:
                continue
            try:
                song["level"] = _level(self.score_path(song["id"]).read_bytes(), song.get("tempo"))
            except OSError:
                song["level"] = None
            changed = True
        if changed:
            self._save_index()
        return [s for s in self.list() if not s.get("catalog_id")]

    def _write(self, song_id, xml, fields):
        (self.dir / f"{song_id}.musicxml").write_bytes(xml)
        self.songs[song_id] = {"id": song_id, **fields}
        self._save_index()

    def delete(self, song_id):
        song = self.songs.pop(song_id, None)
        if song is None:
            return False
        (self.dir / f"{song_id}.musicxml").unlink(missing_ok=True)
        self._save_index()
        if song_id in self.favorites and not song.get("catalog_id"):  # a catalog piece stays starred
            self.set_favorite(song_id, False)
        return True

    def set_selection(self, song_id, selection):
        """Selection is {"start": i, "end": j} (0-based measure indexes, inclusive) or None."""
        song = self.songs[song_id]
        if selection is not None:
            start, end = int(selection["start"]), int(selection["end"])
            if start > end:
                start, end = end, start
            if start < 0 or end >= song["measures"]:
                raise ValueError("selection outside the score")
            selection = {"start": start, "end": end}
        song["selection"] = selection
        self._save_index()
        return song


def file_digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _strip_extension(filename):
    return re.sub(r"\.(mxl|musicxml|xml|pdf|png|jpe?g|tiff?|bmp)$", "", Path(filename).name, flags=re.I)


def title_from_filename(filename):
    """A readable title from a file name: "Romantic_Flight.pdf" -> "Romantic Flight"."""
    return re.sub(r"[_\s]+", " ", _strip_extension(filename)).strip() or "song"


def _trust_omr_text(meta, stem):
    """Text read off a page by OCR is often garbled ("rados’ci", tempo 9 for 90): the file name
    is a safer title, and an implausible tempo is dropped so the metronome keeps its own."""
    tempo = meta.get("tempo")
    return {"title": stem, "composer": None, "tempo": tempo if tempo and 30 <= tempo <= 240 else None}


def _level(xml, tempo):
    """Difficulty for the catalog; None when the score cannot be analysed (it still opens)."""
    try:
        return level(parse_score(xml), float(tempo or 80))
    except Exception:  # odd but loadable files (decimal durations, divisions=0) just get no level
        return None
