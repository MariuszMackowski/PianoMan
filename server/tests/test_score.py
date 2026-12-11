from pathlib import Path

from app.score import parse_score

FIXTURE = (Path(__file__).parent / "fixtures" / "ode_to_joy.musicxml").read_bytes()


def score_xml(measures, divisions=2, staves=1, time=("4", "4")):
    attrs = (f"<attributes><divisions>{divisions}</divisions><time><beats>{time[0]}</beats>"
             f"<beat-type>{time[1]}</beat-type></time><staves>{staves}</staves></attributes>")
    body = "".join(f'<measure number="{i + 1}">{attrs if i == 0 else ""}{m}</measure>' for i, m in enumerate(measures))
    return f"<score-partwise><part-list/><part id='P1'>{body}</part></score-partwise>".encode()


def note(step, octave, duration, extra=""):
    return f"<note>{extra}<pitch><step>{step}</step><octave>{octave}</octave></pitch><duration>{duration}</duration></note>"


def test_fixture_notes_and_measures():
    s = parse_score(FIXTURE)
    assert len(s.notes) == 62
    assert s.measure_lengths == [4.0] * 16
    first = s.notes[0]
    assert (first.measure, first.onset, first.offset, first.midi, first.staff) == (0, 0.0, 0.0, 64, 1)
    # measure 4: E dotted quarter, D eighth, D half
    m4 = [(n.offset, n.midi) for n in s.notes if n.measure == 3]
    assert m4 == [(0.0, 64), (1.5, 62), (2.0, 62)]


def test_chord_notes_share_onset():
    s = parse_score(score_xml([note("C", 4, 8) + note("E", 4, 8, "<chord/>") + note("G", 4, 8, "<chord/>")]))
    assert [(n.onset, n.midi) for n in s.notes] == [(0.0, 60), (0.0, 64), (0.0, 67)]


def test_backup_places_second_staff_at_measure_start():
    left = "<backup><duration>8</duration></backup>" + note("C", 3, 8, "").replace("</note>", "<staff>2</staff></note>")
    s = parse_score(score_xml([note("E", 4, 4) + note("G", 4, 4) + left], staves=2))
    assert [(n.onset, n.midi, n.staff) for n in s.notes] == [(0.0, 48, 2), (0.0, 64, 1), (2.0, 67, 1)]


def test_tie_continuation_is_flagged_and_grace_and_rest_are_skipped():
    m1 = (note("C", 4, 4, "<tie type='start'/>") + note("C", 4, 4, "<tie type='stop'/>"))
    m2 = (note("D", 4, 0, "<grace/>") + "<note><rest/><duration>4</duration></note>" + note("E", 4, 4))
    s = parse_score(score_xml([m1, m2]))
    assert [(n.measure, n.offset, n.midi, n.tied) for n in s.notes] == [
        (0, 0.0, 60, False), (0, 2.0, 60, True), (1, 2.0, 64, False)]


def test_shared_notehead_in_two_voices_is_one_note():
    m1 = note("C", 4, 8) + "<backup><duration>8</duration></backup>" + note("C", 4, 8, "<voice>2</voice>")
    assert len(parse_score(score_xml([m1])).notes) == 1


def test_later_part_with_extra_measure_does_not_crash():
    part = lambda n: "".join(f'<measure number="{i}"><attributes><divisions>1</divisions></attributes>'
                             f'{note("C", 4, 4)}</measure>' for i in range(n))
    xml = f"<score-partwise><part id='P1'>{part(1)}</part><part id='P2'>{part(2)}</part></score-partwise>"
    assert len(parse_score(xml.encode()).measure_starts) == 2


def test_alter_and_pickup_measure_length():
    pickup = note("F", 4, 2, "").replace("<step>F</step>", "<step>F</step><alter>1</alter>")
    s = parse_score(score_xml([pickup, note("G", 4, 8)]))
    assert s.measure_lengths == [1.0, 4.0]
    assert [(n.onset, n.midi) for n in s.notes] == [(0.0, 66), (1.0, 67)]
    assert s.bar_length == 4.0
