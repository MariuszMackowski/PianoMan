"""Generated technique drills in catalog notation: five-finger patterns, scales,
broken chords, chord progressions and rhythm drills, for right, left or both hands."""

# Spelled one-octave scales (tonic first); fifths = key signature.
SCALES = {
    "C": ("C-dur", 0, ["c", "d", "e", "f", "g", "a", "b"]),
    "G": ("G-dur", 1, ["g", "a", "b", "c", "d", "e", "f#"]),
    "D": ("D-dur", 2, ["d", "e", "f#", "g", "a", "b", "c#"]),
    "A": ("A-dur", 3, ["a", "b", "c#", "d", "e", "f#", "g#"]),
    "E": ("E-dur", 4, ["e", "f#", "g#", "a", "b", "c#", "d#"]),
    "F": ("F-dur", -1, ["f", "g", "a", "bb", "c", "d", "e"]),
    "a": ("a-moll", 0, ["a", "b", "c", "d", "e", "f", "g#"]),   # harmonic minor
    "e": ("e-moll", 1, ["e", "f#", "g", "a", "b", "c", "d#"]),
    "d": ("d-moll", -1, ["d", "e", "f", "g", "a", "bb", "c#"]),
}
HAND_NAMES = {"rh": "prawa ręka", "lh": "lewa ręka", "both": "obie ręce"}
LETTERS = "cdefgab"

# Standard one-octave fingerings, up then down (8 + 7 notes).
SCALE_FINGERING = {
    ("rh", "std"): "1 2 3 1 2 3 4 5 4 3 2 1 3 2 1",
    ("lh", "std"): "5 4 3 2 1 3 2 1 2 3 1 2 3 4 5",
    ("rh", "F"): "1 2 3 4 1 2 3 4 3 2 1 4 3 2 1",
    ("lh", "F"): "5 4 3 2 1 3 2 1 2 3 1 2 3 4 5",
}


def _octaves(names, start_octave):
    """Attach octaves to a run of note names, going up: c4 d4 ... b4 c5."""
    out, octave, prev = [], start_octave, None
    for name in names:
        idx = LETTERS.index(name[0])
        if prev is not None and idx <= prev:
            octave += 1
        out.append(f"{name}{octave}")
        prev = idx
    return out


def _start_octave(tonic, hand):
    # keep the right hand around middle C and the left hand an octave lower
    low = LETTERS.index(tonic[0]) >= LETTERS.index("a")
    base = 3 if low else 4
    return base if hand == "rh" else base - 1


def _bars(tokens, per_bar):
    return " | ".join(" ".join(tokens[i:i + per_bar]) for i in range(0, len(tokens), per_bar))


def _with_fingers(notes, fingers, duration):
    out = []
    for i, (note, finger) in enumerate(zip(notes, fingers)):
        out.append(f"{note}{duration if i == 0 else ''}-{finger}")
    return out


def _text(title, fifths, tempo, rh=None, lh=None, time="4/4"):
    lines = [f"title: {title}", "composer: ćwiczenie", f"time: {time}", f"key: {fifths}", f"tempo: {tempo}"]
    if rh:
        lines.append(f"RH: {rh}")
    if lh:
        lines.append(f"LH: {lh}")
    return "\n".join(lines) + "\n"


def _hands(build, hand):
    """build(hand) -> notation for one hand; 'both' plays the same line in both hands."""
    if hand == "both":
        return build("rh"), build("lh")
    return (build("rh"), None) if hand == "rh" else (None, build("lh"))


def five_finger(key, hand):
    name, fifths, scale = SCALES[key]

    def build(h):
        notes = _octaves(scale[:5], _start_octave(scale[0], h))
        fingers = [1, 2, 3, 4, 5] if h == "rh" else [5, 4, 3, 2, 1]
        f = dict(zip(notes, fingers))
        order = [0, 1, 2, 3, 4, 3, 2, 1, 0, 2, 4, 2]
        seq = [notes[i] for i in order]
        toks = [f"{n}{'/4' if i == 0 else ''}-{f[n]}" for i, n in enumerate(seq)]
        return _bars(toks, 4) + f" | {notes[0]}/1-{f[notes[0]]}"

    rh, lh = _hands(build, hand)
    return _text(f"Pięciopalcówka {name} ({HAND_NAMES[hand]})", fifths, 80, rh, lh)


def scale(key, hand):
    name, fifths, notes7 = SCALES[key]
    pattern = "F" if key == "F" else "std"

    def build(h):
        up = _octaves(notes7 + [notes7[0]], _start_octave(notes7[0], h))
        run = up + up[-2::-1]                       # 8 up, 7 down
        fingers = SCALE_FINGERING[(h, pattern)].split()
        toks = _with_fingers(run[:-1], fingers[:-1], "/4")
        return _bars(toks, 4) + f" {run[-1]}/2-{fingers[-1]}"

    rh, lh = _hands(build, hand)
    return _text(f"Gama {name} ({HAND_NAMES[hand]})", fifths, 70, rh, lh)


def _triad(notes7, degree, octave_notes):
    return [octave_notes[degree], octave_notes[degree + 2], octave_notes[degree + 4]]


def broken_chords(key, hand):
    """I-IV-V-I as broken triads, 1-3-5-3."""
    name, fifths, notes7 = SCALES[key]

    def build(h):
        run = _octaves(notes7 * 2, _start_octave(notes7[0], h))
        fingers = ["1", "3", "5", "3"] if h == "rh" else ["5", "3", "1", "3"]
        bars = []
        for degree in (0, 3, 4):
            root, third, fifth = _triad(notes7, degree, run)
            seq = [root, third, fifth, third]
            bars.append(" ".join(f"{n}{'/4' if i == 0 else ''}-{fingers[i]}" for i, n in enumerate(seq)))
        bars.append(f"{run[0]}/1-{fingers[0]}")
        return " | ".join(bars)

    rh, lh = _hands(build, hand)
    return _text(f"Akordy rozłożone {name} ({HAND_NAMES[hand]})", fifths, 70, rh, lh)


def chord_progression(key, hand):
    """I-IV-I-V-I in close position, half notes (the way pop/accompaniment uses them)."""
    name, fifths, notes7 = SCALES[key]

    def build(h):
        run = _octaves(notes7 * 2, _start_octave(notes7[0], h))
        tonic = [run[0], run[2], run[4]]
        sub = [run[0], run[3], run[5]]          # IV in second inversion: 1-4-6
        dom = [_down(run[6]), run[1], run[4]]   # V in first inversion: 7-2-5
        chord = lambda ns, d: f"[{' '.join(ns)}]/{d}"
        return f"{chord(tonic, 2)} {chord(sub, 2)} | {chord(tonic, 2)} {chord(dom, 2)} | {chord(tonic, 1)}"

    rh, lh = _hands(build, hand)
    return _text(f"Akordy I-IV-V {name} ({HAND_NAMES[hand]})", fifths, 70, rh, lh)


def _down(note):
    return note[:-1] + str(int(note[-1]) - 1)


RHYTHMS = [
    ("rytm-1", "Rytm: ćwierćnuty i półnuty", "c4/4 c4 c4/2 | c4/4 c4 c4 c4 | c4/2 c4/4 c4 | c4/1"),
    ("rytm-2", "Rytm: pauzy", "c4/4 r c4 r | c4/2 r/4 c4 | r/4 c4 c4 r | c4/2 r/2"),
    ("rytm-3", "Rytm: ósemki", "c4/4 c4/8 c4 c4/4 c4/8 c4 | c4/8 c4 c4 c4 c4/2 | c4/4 c4/8 c4 c4/8 c4 c4/4 | c4/1"),
    ("rytm-4", "Rytm: ćwierćnuta z kropką", "c4/4. c4/8 c4/2 | c4/4. c4/8 c4/4 c4 | c4/2. c4/4 | c4/4. c4/8 c4/2"),
    ("rytm-5", "Rytm: synkopa", "c4/4 c4/8 c4/4 c4/8 c4/4 | c4/8 c4/4 c4/8 c4/2 | c4/4 c4/8 c4/4 c4/8 c4/4 | c4/1"),
    ("rytm-6", "Rytm: triole", "(3 c4/8 c4 c4) c4/4 (3 c4/8 c4 c4) c4/4 | c4/4 (3 c4/8 c4 c4) c4/2 | (3 c4/8 c4 c4) (3 c4/8 c4 c4) c4/2 | c4/1"),
]


def all_exercises():
    """(id, group, notation text) for every generated drill."""
    out = []
    for key in ("C", "G", "D", "F", "a", "e", "d"):
        for hand in ("rh", "lh", "both"):
            out.append((f"five-{key}-{hand}", "Pięciopalcówki", five_finger(key, hand)))
    for key in ("C", "G", "D", "A", "E", "F", "a", "e", "d"):
        for hand in ("rh", "lh", "both"):
            out.append((f"scale-{key}-{hand}", "Gamy", scale(key, hand)))
    for key in ("C", "G", "F", "a", "d"):
        for hand in ("rh", "lh"):
            out.append((f"broken-{key}-{hand}", "Akordy rozłożone", broken_chords(key, hand)))
    for key in ("C", "G", "F", "a"):
        for hand in ("rh", "lh"):
            out.append((f"chords-{key}-{hand}", "Akordy", chord_progression(key, hand)))
    for rid, title, rh in RHYTHMS:
        out.append((rid, "Rytm", _text(title, 0, 80, rh=rh)))
    return out
