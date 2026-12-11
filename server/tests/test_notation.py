import pytest

from app.notation import NotationError, to_musicxml
from app.score import parse_score

HEADER = "title: T\ntime: 4/4\ntempo: 90\n"


def notes_of(text):
    xml, _meta = to_musicxml(HEADER + text)
    return parse_score(xml).notes


def test_meta_comes_from_header():
    _xml, meta = to_musicxml("title: Test  # comment\ncomposer: X\ncategory: Klasyka\ntime: 3/4\ntempo: 70\nRH: c4/2.")
    assert (meta["title"], meta["composer"], meta["category"], meta["tempo"]) == ("Test", "X", "Klasyka", "70")


def test_pitches_with_accidentals_and_duration_carry_over():
    notes = notes_of("RH: c4/4 f#4 bb3 r")
    assert [(n.midi, n.onset) for n in notes] == [(60, 0), (66, 1), (58, 2)]


def test_dotted_durations():
    notes = notes_of("RH: c4/4. d4/8 e4/2")
    assert [n.onset for n in notes] == [0, 1.5, 2]


def test_chord_with_suffix():
    notes = notes_of("RH: [c4 e4 g4]/2 [d4 f4]/4 r")
    assert [(n.midi, n.onset) for n in notes] == [(60, 0), (64, 0), (67, 0), (62, 2), (65, 2)]


def test_triplet_onsets():
    notes = notes_of("RH: (3 c4/8 d4 e4) f4/4 g4/2")
    assert [round(n.onset, 3) for n in notes] == [0, 0.333, 0.667, 1, 2]


def test_tie_marks_the_held_note():
    notes = notes_of("RH: c4/1~ | c4/2 d4/2")
    assert [(n.midi, n.tied) for n in notes] == [(60, False), (60, True), (62, False)]


def test_tie_on_one_chord_note_ties_only_that_pitch():
    notes = notes_of("RH: [c4 e4 g4~]/2 [c4 e4 g4]/2")
    assert [(n.midi, n.tied) for n in notes if n.onset == 2] == [(60, False), (64, False), (67, True)]


def test_two_hands_make_a_grand_staff():
    notes = notes_of("RH: e4/1 | d4/1\nLH: c3/1 | g2/1")
    assert sorted((n.measure, n.staff, n.midi) for n in notes) == [(0, 1, 64), (0, 2, 48), (1, 1, 62), (1, 2, 43)]


def test_hand_lines_continue_over_lines():
    notes = notes_of("RH: c4/1\n  | d4/1\n  | e4/1")
    assert [n.measure for n in notes] == [0, 1, 2]


def test_pickup_allows_short_first_and_last_measure():
    xml, _ = to_musicxml("title: T\ntime: 3/4\npickup: yes\nRH: g3/4 | c4/2. | c4/2")
    assert len(parse_score(xml).measure_starts) == 3


@pytest.mark.parametrize("body", [
    "RH: c4/4 d4 e4",              # measure too short
    "RH: c4/2 d4 e4",              # measure too long
    "RH: h4/4 c4 c4 c4",           # not a pitch
    "RH: c4/1\nLH: c3/1 | c3/1",   # hands with different measure counts
    "RH: c4/4~ r c4 d4",           # tie not followed by the same pitch
    "RH: c4/1~",                   # tie into nothing
    "RH: c4/32. c4/64 c4/2. c4/8",  # dotted 32nd does not fit the divisions
    "RH:\nLH: c3/1",               # empty hand
])
def test_bad_notation_is_rejected(body):
    with pytest.raises(NotationError):
        to_musicxml(HEADER + body)


@pytest.mark.parametrize("time", ["4/0", "0/4", "3/5", "x"])
def test_bad_time_signature_is_rejected(time):
    with pytest.raises(NotationError):
        to_musicxml(f"title: T\ntime: {time}\nRH: c4/1")
