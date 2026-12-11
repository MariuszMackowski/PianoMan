"""Song library on disk: one plain MusicXML file per song plus a JSON index."""
import json
import re
import secrets
from pathlib import Path

from .musicxml import parse_meta, unpack

MAX_UPLOAD_BYTES = 20 * 1024 * 1024


class SongStore:
    def __init__(self, directory: Path):
        self.dir = directory
        self.dir.mkdir(parents=True, exist_ok=True)
        self.index_path = self.dir / "songs.json"
        self.songs = self._load_index()

    def _load_index(self):
        if self.index_path.exists():
            return json.loads(self.index_path.read_text())
        return {}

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

    def add(self, data: bytes, filename: str):
        """Store an uploaded .musicxml/.xml/.mxl file; raises ScoreError for unreadable files."""
        if len(data) > MAX_UPLOAD_BYTES:
            raise ValueError("file too large")
        xml = unpack(data)
        stem = re.sub(r"\.(mxl|musicxml|xml)$", "", Path(filename).name, flags=re.I) or "song"
        meta = parse_meta(xml, fallback_title=stem)
        song_id = secrets.token_hex(4)
        (self.dir / f"{song_id}.musicxml").write_bytes(xml)
        self.songs[song_id] = {"id": song_id, "filename": Path(filename).name, "selection": None, **meta}
        self._save_index()
        return self.songs[song_id]

    def delete(self, song_id):
        if self.songs.pop(song_id, None) is None:
            return False
        (self.dir / f"{song_id}.musicxml").unlink(missing_ok=True)
        self._save_index()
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
