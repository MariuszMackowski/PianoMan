"""Extract the notes a player is expected to strike from a partwise MusicXML score.

Positions are in quarter notes. Repeats are not expanded: the score is read
linearly, the same way it is drawn on screen.
"""
import xml.etree.ElementTree as ET
from dataclasses import asdict, dataclass

from .musicxml import ScoreError

STEP_SEMITONES = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}


@dataclass(frozen=True)
class Note:
    id: int
    measure: int       # 0-based index of the measure in the part
    onset: float       # quarters from the start of the score
    offset: float      # quarters from the start of its measure
    midi: int
    staff: int         # 1-based, counted across parts (part 1 staff 2 -> 2)
    tied: bool = False # held over from the previous note, not struck again
    duration: float = 0.0  # in quarters, as written (a tie's continuation is a separate note)

    def to_dict(self):
        return asdict(self)


@dataclass
class Score:
    notes: list
    measure_starts: list   # quarters from the start of the score
    measure_lengths: list  # quarters actually filled in each measure
    beats: int
    beat_type: int

    @property
    def bar_length(self):
        """Nominal length of a full bar in quarters, from the first time signature."""
        return self.beats * 4 / self.beat_type


def _midi(pitch):
    step = pitch.findtext("step")
    octave = pitch.findtext("octave")
    if step not in STEP_SEMITONES or octave is None:
        return None
    alter = float(pitch.findtext("alter") or 0)
    return (int(octave) + 1) * 12 + STEP_SEMITONES[step] + round(alter)


def _is_tie_continuation(note):
    return any(t.get("type") == "stop" for t in note.findall("tie"))


def _read_part(part, staff_offset):
    """Returns (raw notes as tuples, measure lengths) for one <part>."""
    divisions = 1
    raw, lengths = [], []
    for m_index, measure in enumerate(part.findall("measure")):
        pos = 0  # in divisions
        longest = 0
        last_onset = 0
        for el in measure:
            if el.tag == "attributes" and el.findtext("divisions"):
                divisions = int(el.findtext("divisions"))
            elif el.tag == "backup":
                pos -= int(el.findtext("duration") or 0)
            elif el.tag == "forward":
                pos += int(el.findtext("duration") or 0)
            elif el.tag == "note":
                if el.find("grace") is not None:
                    continue
                duration = int(el.findtext("duration") or 0)
                if el.find("chord") is not None:
                    onset = last_onset
                else:
                    onset = pos
                    pos += duration
                last_onset = onset
                pitch = el.find("pitch")
                if pitch is not None and el.find("cue") is None:
                    midi = _midi(pitch)
                    if midi is not None:
                        staff = int(el.findtext("staff") or 1) + staff_offset
                        raw.append((m_index, onset / divisions, midi, staff, _is_tie_continuation(el),
                                    duration / divisions))
            longest = max(longest, pos)
        lengths.append(longest / divisions)
    return raw, lengths


def _staff_count(part):
    counts = [int(s.text) for s in part.iter("staves") if s.text and s.text.isdigit()]
    return max(counts, default=1)


def parse_score(xml: bytes) -> Score:
    try:
        root = ET.fromstring(xml)
    except ET.ParseError as exc:
        raise ScoreError(f"not valid XML: {exc}") from exc
    parts = root.findall("part")
    if root.tag != "score-partwise" or not parts:
        raise ScoreError("expected a partwise score with at least one part")

    raw, lengths, staff_offset = [], None, 0
    for part in parts:
        part_raw, part_lengths = _read_part(part, staff_offset)
        raw += part_raw
        if lengths is None:
            lengths = part_lengths
        else:  # parts should agree; take the longest so no note falls outside its measure
            merged = [max(a, b) for a, b in zip(lengths, part_lengths)]
            lengths = merged + lengths[len(merged):] + part_lengths[len(merged):]
        staff_offset += _staff_count(part)

    starts, total = [], 0.0
    for length in lengths:
        starts.append(total)
        total += length

    # One key per (time, pitch, staff): a notehead shared by two voices is struck once.
    unique = {}
    for m, off, midi, staff, tied, duration in raw:
        key = (m, round(off, 6), midi, staff)
        was_tied, longest = unique.get(key, (True, 0.0))
        unique[key] = (was_tied and tied, max(longest, duration))  # struck if any copy is struck
    ordered = sorted(unique.items(), key=lambda kv: (starts[kv[0][0]] + kv[0][1], kv[0][2], kv[0][3]))
    notes = [
        Note(id=i, measure=m, onset=round(starts[m] + off, 6), offset=off, midi=midi, staff=staff, tied=tied,
             duration=round(duration, 6))
        for i, ((m, off, midi, staff), (tied, duration)) in enumerate(ordered)
    ]
    beats = root.findtext(".//time/beats")
    beat_type = root.findtext(".//time/beat-type")
    return Score(
        notes=notes,
        measure_starts=starts,
        measure_lengths=lengths,
        beats=max(1, int(beats)) if beats and beats.isdigit() else 4,
        beat_type=max(1, int(beat_type)) if beat_type and beat_type.isdigit() else 4,
    )
