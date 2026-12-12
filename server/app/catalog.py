"""Built-in catalog: hand-written pieces (catalog/pieces/*.txt) plus generated drills.

Entries are converted to MusicXML once at startup. Opening an entry copies it into
the song library (once), so practice, selection and history work as for uploads.
"""
import json
import logging
from dataclasses import dataclass
from pathlib import Path

from .difficulty import level
from .exercises import all_exercises
from .notation import to_musicxml
from .score import parse_score

log = logging.getLogger("pianoman.catalog")

PIECES_DIR = Path(__file__).resolve().parent.parent / "catalog" / "pieces"
CATEGORY_ORDER = ["Ćwiczenia", "Melodie", "Klasyka"]
MASTERED_SCORE = 90


@dataclass
class Entry:
    id: str
    title: str
    composer: str
    category: str
    group: str
    level: int
    hands: str        # "rh", "lh" or "both"
    measures: int
    tempo: float
    beats: int
    beat_type: int
    xml: bytes

    def to_dict(self):
        return {k: v for k, v in self.__dict__.items() if k != "xml"}


def hands_of(score):
    staves = {n.staff for n in score.notes}
    if staves == {1}:
        return "rh"
    if staves == {2}:
        return "lh"
    return "both"


def _entry(entry_id, category, group, text):
    xml, meta = to_musicxml(text)
    score = parse_score(xml)
    tempo = float(meta.get("tempo", 80))
    return Entry(
        id=entry_id, title=meta.get("title", entry_id), composer=meta.get("composer", ""),
        category=meta.get("category", category), group=group, level=level(score, tempo),
        hands=hands_of(score), measures=len(score.measure_starts), tempo=tempo,
        beats=score.beats, beat_type=score.beat_type, xml=xml,
    )


def load_catalog(pieces_dir=PIECES_DIR):
    """All entries keyed by id. A broken piece is logged and skipped, not fatal."""
    entries = {}
    for path in sorted(pieces_dir.glob("*.txt")):
        try:
            e = _entry(f"piece-{path.stem}", "Melodie", "", path.read_text(encoding="utf-8"))
            e.group = e.category
            entries[e.id] = e
        except Exception as exc:  # one bad file must not stop the server from starting
            log.error("Catalog piece %s skipped: %r", path.name, exc)
    for entry_id, group, text in all_exercises():
        entries[f"ex-{entry_id}"] = _entry(f"ex-{entry_id}", "Ćwiczenia", group, text)
    return entries


def read_progress(history_path, pieces):
    """Practice summary per song id from history.jsonl.

    ``pieces`` maps song id -> (measures, hands) and decides which passes were full runs:
    the whole piece with every hand it has. Only those count as ``best``; a perfect
    fragment or one hand of a two-hand piece shows up in ``best_any``.
    """
    progress = {}
    if not history_path or not Path(history_path).exists():
        return progress
    with open(history_path, encoding="utf-8") as f:
        for line in f:
            try:
                h = json.loads(line)
            except ValueError:
                continue
            if not isinstance(h, dict) or not isinstance(h.get("score"), (int, float)):
                continue
            song_id = h.get("song_id")
            p = progress.setdefault(song_id, {"best": 0, "best_any": 0, "passes": 0, "last": None})
            p["best_any"] = max(p["best_any"], h["score"])
            if _full_run(h, pieces.get(song_id)):
                p["best"] = max(p["best"], h["score"])
            p["passes"] += 1
            p["last"] = max(p["last"] or "", str(h.get("at", "")))
    return progress


def _full_run(entry, piece):
    if piece is None:
        return False
    measures, hands = piece
    covers = entry.get("range") == [0, measures - 1]
    return covers and (entry.get("hands", "both") == "both" or hands in ("rh", "lh"))


def recommend(items, limit=3):
    """Next things to practise: unmastered entries at or just above the level you have mastered."""
    mastered = [i["level"] for i in items if (i.get("progress") or {}).get("best", 0) >= MASTERED_SCORE]
    current = max(mastered, default=1)
    candidates = [
        i for i in items
        if i["level"] <= current + 1 and (i.get("progress") or {}).get("best", 0) < MASTERED_SCORE
    ]
    # started but unfinished first, then the hardest you can reach, pieces before drills
    candidates.sort(key=lambda i: (
        -((i.get("progress") or {}).get("passes", 0) > 0),
        -i["level"],
        i["category"] == "Ćwiczenia",
    ))
    picked, groups = [], set()
    for item in candidates:  # variety: one per group
        if item["group"] in groups:
            continue
        picked.append(item["id"])
        groups.add(item["group"])
        if len(picked) == limit:
            break
    return picked


def listing(entries, store, history_path):
    """Catalog entries and the user's uploads as one list for the catalog tab, with progress."""
    uploads = store.uploads()
    pieces = {e.id: (e.measures, e.hands) for e in entries.values()}
    pieces.update({s["id"]: (s["measures"], None) for s in uploads})
    progress = read_progress(history_path, pieces)
    items = []
    for e in entries.values():  # a catalog copy's song id is the entry id, so history outlives the copy
        items.append({**e.to_dict(), "kind": "catalog", "song_id": e.id, "progress": progress.get(e.id)})
    for song in uploads:
        items.append({
            "id": song["id"], "kind": "upload", "song_id": song["id"], "title": song["title"],
            "composer": song.get("composer") or "", "category": "Moje", "group": "Moje",
            "level": song.get("level"), "hands": None, "measures": song["measures"],
            "tempo": song.get("tempo"), "beats": song["beats"], "beat_type": song["beat_type"],
            "progress": progress.get(song["id"]), "source": song.get("source", "upload"),
        })
    for item in items:
        item["favorite"] = item["id"] in store.favorites
    ranked = [i for i in items if i["level"]]
    return {"items": items, "categories": CATEGORY_ORDER + ["Moje"], "recommended": recommend(ranked)}
