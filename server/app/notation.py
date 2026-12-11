"""A compact text notation for the built-in catalog, converted to MusicXML.

Example::

    title: Oda do radości
    composer: L. van Beethoven
    time: 4/4
    key: 0            # fifths: 2 = D major, -1 = F major
    tempo: 90         # quarter notes per minute
    pickup: yes       # optional: the first (and last) measure may be short
    lh_clef: G        # optional, default F
    RH: e4/4-3 e4 f4 g4 | g4 f4 e4 d4 | ...
    LH: c3/1 | g2/1 | ...

Tokens, separated by spaces; measures by ``|``:

- note ``c4``, ``f#3``, ``bb2``; rest ``r``; chord ``[c3 e3 g3]``
- duration ``/1 /2 /4 /8 /16 /32``, ``.`` dots it; it carries over to the next tokens
- ``-3`` fingering, ``~`` ties into the next note of the same pitch
- ``(3 a/8 b c)`` triplet: three notes in the time of two

Every measure must fill its time signature (except a declared pickup and the
matching last measure), so rhythm typos are caught when the catalog loads.
"""
import re
from dataclasses import dataclass, field
from fractions import Fraction
from xml.sax.saxutils import escape

DIVISIONS = 24  # per quarter: fits 32nds (3), 16th triplets (4) and 8th triplets (8)
TYPES = {1: "whole", 2: "half", 4: "quarter", 8: "eighth", 16: "16th", 32: "32nd"}
STEPS = "cdefgab"
TOKEN_RE = re.compile(
    r"^(?P<pitch>r|[a-g](?:##|#|bb|b)?\d)"
    r"(?:/(?P<dur>1|2|4|8|16|32)(?P<dot>\.?))?"
    r"(?:-(?P<finger>[1-5]))?(?P<tie>~)?$"
)


CHORD_SUFFIX_RE = re.compile(r"^\](?:/(?P<dur>1|2|4|8|16|32)(?P<dot>\.?))?(?P<tie>~)?$")


class NotationError(ValueError):
    pass


@dataclass
class Event:
    pitches: list            # [] for a rest, else [(step, alter, octave)]
    base: int                # 4 = quarter
    dotted: bool
    triplet: str = ""        # "", "start", "mid", "stop"
    finger: str = None
    tied: set = field(default_factory=set)  # pitches tied into the next event

    @property
    def length(self):
        """Length in quarters."""
        value = Fraction(4, self.base) * (Fraction(3, 2) if self.dotted else 1)
        return value * Fraction(2, 3) if self.triplet else value


def parse_header(text):
    meta, hands = {}, {}
    current = None
    for raw in text.splitlines():
        if raw.lstrip().startswith("#"):
            continue
        line = re.sub(r"\s#.*$", "", raw).rstrip()  # comments need a space before '#'; sharps never have one
        if not line.strip():
            continue
        m = re.match(r"^(RH|LH):(.*)$", line.strip())
        if m:
            current = m.group(1)
            hands[current] = m.group(2)
        elif current and not re.match(r"^\w+:", line.strip()):
            hands[current] += " " + line.strip()
        else:
            key, _, value = line.partition(":")
            meta[key.strip()] = value.strip()
            current = None
    return meta, hands


def _pitch(token):
    step = token[0]
    acc = token[1:-1]
    alter = {"": 0, "#": 1, "##": 2, "b": -1, "bb": -2}[acc]
    return step.upper(), alter, int(token[-1])


def _tokens(measure_text):
    """Split a measure into tokens, keeping chords and triplet groups together."""
    # "]" keeps what follows it attached, so a chord can carry its duration: [c3 e3]/2
    text = measure_text.replace("[", " [ ").replace("]", " ]").replace("(3", " (3 ").replace(")", " ) ")
    return text.split()


def parse_hand(text, hand):
    """Return a list of measures, each a list of Events."""
    measures = []
    base, dotted = 4, False
    for m_index, chunk in enumerate(text.split("|")):
        if not chunk.strip():
            continue
        events, chord, in_triplet = [], None, None
        for tok in _tokens(chunk):
            if tok == "[":
                chord = []
                continue
            if tok == "(3":
                in_triplet = []
                continue
            if tok == ")":
                if not in_triplet or len(in_triplet) != 3:
                    raise NotationError(f"{hand} measure {m_index + 1}: a triplet needs exactly 3 notes")
                for i, ev in enumerate(in_triplet):
                    ev.triplet = "start" if i == 0 else "stop" if i == 2 else "mid"
                in_triplet = None
                continue
            if tok.startswith("]"):
                if not chord:
                    raise NotationError(f"{hand} measure {m_index + 1}: empty chord")
                suffix = CHORD_SUFFIX_RE.match(tok)
                if not suffix:
                    raise NotationError(f"{hand} measure {m_index + 1}: cannot read {tok!r}")
                last = chord[-1]
                if suffix.group("dur"):  # [c e g]/2 ; otherwise the last note's duration applies
                    base, dotted = int(suffix.group("dur")), bool(suffix.group("dot"))
                    last = (last[0], base, dotted, last[3], last[4])
                tie_all = bool(suffix.group("tie"))
                ev = Event([c[0] for c in chord], last[1], last[2], finger=None,
                           tied={c[0] for c in chord if c[4] or tie_all})
                (in_triplet if in_triplet is not None else events).append(ev)
                if in_triplet is not None:
                    events.append(ev)
                chord = None
                continue
            m = TOKEN_RE.match(tok)
            if not m:
                raise NotationError(f"{hand} measure {m_index + 1}: cannot read {tok!r}")
            if m.group("dur"):
                base, dotted = int(m.group("dur")), bool(m.group("dot"))
            pitch = None if m.group("pitch") == "r" else _pitch(m.group("pitch"))
            if chord is not None:
                if pitch is None:
                    raise NotationError(f"{hand} measure {m_index + 1}: rest inside a chord")
                chord.append((pitch, base, dotted, m.group("finger"), bool(m.group("tie"))))
                continue
            if pitch is None and m.group("tie"):
                raise NotationError(f"{hand} measure {m_index + 1}: a rest cannot be tied")
            ev = Event([pitch] if pitch else [], base, dotted, finger=m.group("finger"),
                       tied={pitch} if m.group("tie") else set())
            if in_triplet is not None:
                in_triplet.append(ev)
            events.append(ev)
        if chord is not None or in_triplet is not None:
            raise NotationError(f"{hand} measure {m_index + 1}: unclosed chord or triplet")
        measures.append(events)
    _check_events(measures, hand)
    return measures


def _check_events(measures, hand):
    """Every tie must lead into the same pitch, and every length must fit the MusicXML divisions."""
    pending = set()
    for m_index, events in enumerate(measures):
        for ev in events:
            where = f"{hand} measure {m_index + 1}"
            if pending - set(ev.pitches):
                raise NotationError(f"{where}: a tie is not followed by the same pitch")
            if (ev.length * DIVISIONS).denominator != 1:
                raise NotationError(f"{where}: this note length is too short to write")
            pending = ev.tied
    if pending:
        raise NotationError(f"{hand}: the last note is tied to nothing")


def _check_lengths(hands, bar, pickup):
    if any(not m for m in hands.values()):
        raise NotationError("a hand line has no measures")
    counts = {len(m) for m in hands.values()}
    if len(counts) != 1:
        raise NotationError(f"hands have different numbers of measures: { {h: len(m) for h, m in hands.items()} }")
    for hand, measures in hands.items():
        lengths = [sum((e.length for e in m), Fraction(0)) for m in measures]
        for i, length in enumerate(lengths):
            short_ok = pickup and (i == 0 or (i == len(lengths) - 1 and length + lengths[0] == bar))
            if length != bar and not (short_ok and 0 < length < bar):
                raise NotationError(f"{hand} measure {i + 1} lasts {length} quarters, expected {bar}")
    first = {h: sum((e.length for e in m[0]), Fraction(0)) for h, m in hands.items()}
    if len(set(first.values())) != 1:
        raise NotationError(f"hands disagree on the first measure's length: {first}")


def _note_xml(ev, pitch, staff, voice, is_chord, ties):
    dur = int(ev.length * DIVISIONS)
    parts = ["<note>"]
    if is_chord:
        parts.append("<chord/>")
    if pitch is None:
        parts.append("<rest/>")
    else:
        step, alter, octave = pitch
        parts.append(f"<pitch><step>{step}</step>{f'<alter>{alter}</alter>' if alter else ''}<octave>{octave}</octave></pitch>")
    parts.append(f"<duration>{dur}</duration>")
    tied_in = pitch is not None and pitch in ties
    if tied_in:
        parts.append('<tie type="stop"/>')
    if pitch is not None and pitch in ev.tied:
        parts.append('<tie type="start"/>')
    parts.append(f"<voice>{voice}</voice><type>{TYPES[ev.base]}</type>")
    if ev.dotted:
        parts.append("<dot/>")
    if ev.triplet:
        parts.append("<time-modification><actual-notes>3</actual-notes><normal-notes>2</normal-notes></time-modification>")
    parts.append(f"<staff>{staff}</staff>")
    notations = []
    if tied_in:
        notations.append('<tied type="stop"/>')
    if pitch is not None and pitch in ev.tied:
        notations.append('<tied type="start"/>')
    if ev.triplet in ("start", "stop") and not is_chord:
        notations.append(f'<tuplet type="{ev.triplet}"/>')
    if ev.finger and not is_chord:
        notations.append(f"<technical><fingering>{ev.finger}</fingering></technical>")
    if notations:
        parts.append(f"<notations>{''.join(notations)}</notations>")
    parts.append("</note>")
    return "".join(parts)


def _measure_notes(events, staff, voice, ties, full_rest):
    if not events:
        return f'<note><rest measure="yes"/><duration>{full_rest}</duration><voice>{voice}</voice><staff>{staff}</staff></note>'
    out = []
    for ev in events:
        if not ev.pitches:
            out.append(_note_xml(ev, None, staff, voice, False, ties))
            continue
        for i, pitch in enumerate(ev.pitches):
            out.append(_note_xml(ev, pitch, staff, voice, i > 0, ties))
        ties.clear()
        ties.update(ev.tied)
    return "".join(out)


def _time_signature(value):
    m = re.fullmatch(r"\s*(\d+)\s*/\s*(1|2|4|8|16|32)\s*", value)
    if not m or not 1 <= int(m.group(1)) <= 12:
        raise NotationError(f"bad time signature {value!r}")
    return int(m.group(1)), int(m.group(2))


def to_musicxml(text):
    """Convert catalog notation to MusicXML bytes; raises NotationError with the measure at fault."""
    meta, raw_hands = parse_header(text)
    if "RH" not in raw_hands and "LH" not in raw_hands:
        raise NotationError("no RH: or LH: line")
    beats, beat_type = _time_signature(meta.get("time", "4/4"))
    bar = Fraction(beats * 4, beat_type)
    pickup = meta.get("pickup", "no").lower() in ("yes", "true", "1")
    hands = {h: parse_hand(t, h) for h, t in raw_hands.items()}
    _check_lengths(hands, bar, pickup)
    two_staves = "LH" in hands
    n_measures = len(next(iter(hands.values())))
    fifths = int(meta.get("key", "0"))
    tempo = meta.get("tempo")
    lh_clef = meta.get("lh_clef", "F").upper()

    body = []
    ties = {"RH": set(), "LH": set()}
    for i in range(n_measures):
        first = hands[next(iter(hands))][i]
        length = int(sum((e.length for e in first), Fraction(0)) * DIVISIONS)
        attrs = ""
        if i == 0:
            clefs = '<clef number="1"><sign>G</sign><line>2</line></clef>'
            if two_staves:
                clefs += (f'<clef number="2"><sign>{lh_clef}</sign><line>{4 if lh_clef == "F" else 2}</line></clef>')
            attrs = (f"<attributes><divisions>{DIVISIONS}</divisions><key><fifths>{fifths}</fifths></key>"
                     f"<time><beats>{beats}</beats><beat-type>{beat_type}</beat-type></time>"
                     f"{'<staves>2</staves>' if two_staves else ''}{clefs}</attributes>")
            if tempo:
                attrs += ('<direction placement="above"><direction-type><metronome><beat-unit>quarter</beat-unit>'
                          f'<per-minute>{tempo}</per-minute></metronome></direction-type><sound tempo="{tempo}"/></direction>')
        notes = _measure_notes(hands["RH"][i] if "RH" in hands else [], 1, 1, ties["RH"], length)
        if two_staves:
            notes += f"<backup><duration>{length}</duration></backup>"
            notes += _measure_notes(hands["LH"][i], 2, 5, ties["LH"], length)
        implicit = ' implicit="yes"' if pickup and i == 0 else ""
        barline = '<barline location="right"><bar-style>light-heavy</bar-style></barline>' if i == n_measures - 1 else ""
        number = i if pickup else i + 1
        body.append(f'<measure number="{number}"{implicit}>{attrs}{notes}{barline}</measure>')

    title = escape(meta.get("title", "Bez tytułu"))
    composer = meta.get("composer")
    ident = f'<identification><creator type="composer">{escape(composer)}</creator></identification>' if composer else ""
    xml = ('<?xml version="1.0" encoding="UTF-8"?>'
           f'<score-partwise version="4.0"><work><work-title>{title}</work-title></work>{ident}'
           '<part-list><score-part id="P1"><part-name>Piano</part-name></score-part></part-list>'
           f'<part id="P1">{"".join(body)}</part></score-partwise>')
    return xml.encode("utf-8"), meta
