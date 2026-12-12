"""Generated technique drills in catalog notation: five-finger patterns, scales,
broken chords, chord progressions, jazz chords and rhythm drills, for right, left or both hands."""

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


# --- jazz -------------------------------------------------------------------------------------
# Voicings are spelled by hand per key: jazz drills live on smooth voice leading, which a
# generic transposition would get wrong (octave jumps, odd spellings).

SEVENTHS = {  # diatonic seventh chords, root position: Imaj7 ii7 iii7 IVmaj7 V7 vi7 viiø7 Imaj7
    "C": ("C-dur", 0, ["c", "d", "e", "f", "g", "a", "b"]),
    "F": ("F-dur", -1, ["f", "g", "a", "bb", "c", "d", "e"]),
}

# key: (name, fifths, ii-V-I chord names, LH roots, guide tones 3rd below, guide tones 7th below,
#       rootless "A" voicings: ii9, V13, Imaj9)
TWO_FIVE_ONE = {
    "C": ("C-dur", 0, "Dm7 – G7 – Cmaj7", ["d3", "g2", "c3"],
          ["f4 c5", "f4 b4", "e4 b4"], ["c4 f4", "b3 f4", "b3 e4"],
          ["f4 a4 c5 e5", "f4 a4 b4 e5", "e4 g4 b4 d5"]),
    "F": ("F-dur", -1, "Gm7 – C7 – Fmaj7", ["g2", "c3", "f2"],
          ["bb3 f4", "bb3 e4", "a3 e4"], ["f4 bb4", "e4 bb4", "e4 a4"],
          ["bb3 d4 f4 a4", "bb3 d4 e4 a4", "a3 c4 e4 g4"]),
    "Bb": ("B-dur", -2, "Cm7 – F7 – B♭maj7", ["c3", "f2", "bb2"],
           ["eb4 bb4", "eb4 a4", "d4 a4"], ["bb3 eb4", "a3 eb4", "a3 d4"],
           ["eb4 g4 bb4 d5", "eb4 g4 a4 d5", "d4 f4 a4 c5"]),
    "G": ("G-dur", 1, "Am7 – D7 – Gmaj7", ["a2", "d3", "g2"],
          ["c4 g4", "c4 f#4", "b3 f#4"], ["g4 c5", "f#4 c5", "f#4 b4"],
          ["c4 e4 g4 b4", "c4 e4 f#4 b4", "b3 d4 f#4 a4"]),
}

# 12-bar blues in C: I7 I7 I7 I7 | IV7 IV7 I7 I7 | V7 IV7 I7 V7
BLUES_FORM = ["C", "C", "C", "C", "F", "F", "C", "C", "G", "F", "C", "G"]
BLUES_SHELLS = {"C": "c3 bb3", "F": "f2 eb3", "G": "g2 f3"}       # root + 7th
BLUES_GUIDES = {"C": "e4 bb4", "F": "eb4 a4", "G": "f4 b4"}       # 3rd + 7th, smooth moves
BLUES_ROOTS = {"C": "c3", "F": "f2", "G": "g2"}


def _chord(notes, duration=""):
    return f"[{notes}]{duration}"


def seventh_chords(key, hand):
    """Every diatonic seventh chord of the key, two per bar, then the tonic again."""
    name, fifths, notes7 = SEVENTHS[key]

    def build(h):
        octave = _start_octave(notes7[0], h)
        if h == "lh" and LETTERS.index(notes7[0][0]) >= LETTERS.index("f"):
            octave -= 1  # the chords climb two octaves' worth: keep the left hand low
        run = _octaves(notes7 * 3, octave)
        chords = [_chord(" ".join(run[d:d + 7:2]), "/2" if d == 0 else "") for d in range(7)]
        chords.append(_chord(" ".join(run[7:14:2])))
        return _bars(chords, 2) + " | " + _chord(" ".join(run[7:14:2]), "/1")

    rh, lh = _hands(build, hand)
    return _text(f"Akordy septymowe {name} ({HAND_NAMES[hand]})", fifths, 60, rh, lh)


def two_five_one_guide_tones(key):
    """ii-V-I with only the 3rd and 7th over the root: the sound of jazz harmony in two notes.
    Played twice: 3rd at the bottom first, then 7th at the bottom."""
    name, fifths, chords, roots, low3, low7, _ = TWO_FIVE_ONE[key]
    rh = " | ".join(_chord(v, "/1" if i == 0 else "") for i, v in enumerate(low3 + low7))
    lh = " | ".join(f"{r}{'/1' if i == 0 else ''}" for i, r in enumerate(roots * 2))
    return _text(f"II-V-I {name}: tercja i septyma ({chords})", fifths, 60, rh, lh)


def two_five_one_rootless(key):
    """ii9-V13-Imaj9 with the root in the left hand and a four-note rootless voicing on top."""
    name, fifths, chords, roots, _, _, voicings = TWO_FIVE_ONE[key]
    rh = " | ".join(_chord(v, "/1" if i == 0 else "") for i, v in enumerate(voicings + voicings[-1:]))
    lh = " | ".join(f"{r}{'/1' if i == 0 else ''}" for i, r in enumerate(roots + roots[-1:]))
    return _text(f"II-V-I {name}: akordy bez prymy ({chords})", fifths, 60, rh, lh)


def blues(hand):
    """12-bar blues in C: shells (root + 7th) in the left hand; with both hands the right
    hand adds the 3rd and 7th over the bass."""
    if hand == "lh":
        lh = " | ".join(f"{_chord(BLUES_SHELLS[c], '/2' if i == 0 else '')} {_chord(BLUES_SHELLS[c])}"
                        for i, c in enumerate(BLUES_FORM))
        return _text("Blues C: akordy w lewej ręce", 0, 80, lh=lh)
    rh = " | ".join(f"{_chord(BLUES_GUIDES[c], '/2' if i == 0 else '')} {_chord(BLUES_GUIDES[c])}"
                    for i, c in enumerate(BLUES_FORM))
    lh = " | ".join(f"{BLUES_ROOTS[c]}{'/1' if i == 0 else ''}" for i, c in enumerate(BLUES_FORM))
    return _text("Blues C: tercja i septyma nad basem (obie ręce)", 0, 80, rh, lh)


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
    for key in SEVENTHS:
        for hand in ("rh", "lh"):
            out.append((f"jazz-7th-{key}-{hand}", "Akordy jazzowe", seventh_chords(key, hand)))
    for key in TWO_FIVE_ONE:
        out.append((f"jazz-251-guide-{key}", "Akordy jazzowe", two_five_one_guide_tones(key)))
    for key in ("C", "F"):
        out.append((f"jazz-251-rootless-{key}", "Akordy jazzowe", two_five_one_rootless(key)))
    for hand in ("lh", "both"):
        out.append((f"jazz-blues-{hand}", "Akordy jazzowe", blues(hand)))
    for rid, title, rh in RHYTHMS:
        out.append((rid, "Rytm", _text(title, 0, 80, rh=rh)))
    return out
