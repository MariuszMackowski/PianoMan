import pytest

from app.exercise import Exercise
from app.score import Note, Score

QS = 0.5  # 120 quarter notes per minute


def make_score(notes, lengths=(4.0, 4.0)):
    starts, total = [], 0.0
    for length in lengths:
        starts.append(total)
        total += length
    objs = [Note(id=i, measure=m, onset=starts[m] + off, offset=off, midi=midi, staff=staff)
            for i, (m, off, midi, staff) in enumerate(notes)]
    return Score(notes=objs, measure_starts=starts, measure_lengths=list(lengths), beats=4, beat_type=4)


SCORE = make_score([(0, 0.0, 60, 1), (0, 1.0, 62, 1), (0, 2.0, 64, 1), (1, 0.0, 48, 2)])


def run(**kw):
    """Exercise over measure 1 only, downbeat at t=10: count-in bar of 2 s, so notes at 12, 12.5, 13."""
    ex = Exercise(SCORE, 0, 0, QS, tolerance=0.1, **{"loop": False, **kw})
    ex.begin(10.0)
    return ex


def results(updates):
    return [(u["id"], u["result"]) for u in updates if u["type"] == "mark"]


@pytest.mark.parametrize("t, expected", [(12.05, "ok"), (11.95, "ok"), (12.2, "late"), (11.8, "early")])
def test_timing_classification(t, expected):
    assert results(run().on_note(t, 60)) == [(0, expected)]


def test_wrong_pitch_marks_nearest_note_and_can_be_corrected():
    ex = run()
    assert results(ex.on_note(12.0, 61)) == [(0, "wrong")]
    assert results(ex.on_note(12.15, 60)) == [(0, "late")]
    assert ex.passes[0].stats.wrong == 0 and ex.passes[0].stats.late == 1


def test_note_far_from_any_expected_is_extra():
    ex = run()
    updates = ex.on_note(14.5, 70)
    assert updates == [{"type": "extra", "midi": 70, "t": 14.5}]


def test_count_in_notes_are_ignored_by_window():
    assert run().on_note(10.5, 60)[0]["type"] == "extra"


def test_missed_notes_and_pass_summary():
    ex = run()
    ex.on_note(12.0, 60)
    ex.on_note(12.5, 62)
    updates = ex.advance(20.0)
    assert results(updates) == [(2, "missed")]
    done = [u for u in updates if u["type"] == "pass_done"][0]["stats"]
    assert (done["ok"], done["missed"], done["total"], done["score"]) == (2, 1, 3, 67)
    assert ex.finished


def test_hand_filter_keeps_only_that_staff():
    ex = Exercise(SCORE, 0, 1, QS, tolerance=0.1, hands="left")
    assert [n.midi for n in ex.notes] == [48]


def test_loop_second_pass_is_scored_separately():
    ex = run(loop=True)  # period is one bar = 2 s, so pass 1 starts at 14
    update = ex.on_note(14.0, 60)[0]
    assert (update["pass"], update["id"], update["result"]) == (1, 0, "ok")
    assert ex.passes[1].results == {0: "ok"}


def test_pickup_measure_is_aligned_to_end_of_first_bar():
    score = make_score([(0, 0.0, 67, 1), (1, 0.0, 72, 1)], lengths=(1.0, 4.0))
    ex = Exercise(score, 0, 1, QS, tolerance=0.1, loop=False)
    ex.begin(10.0)
    # count-in 2 s, then the one-beat pickup starts 3 beats into the next bar
    assert ex.expected_time(score.notes[0], 0) == pytest.approx(13.5)
    assert ex.expected_time(score.notes[1], 0) == pytest.approx(14.0)
    assert ex.period == pytest.approx(4.0)  # pickup + full bar round up to two whole bars


def test_position_reports_measure_and_none_during_count_in():
    ex = Exercise(SCORE, 0, 1, QS, tolerance=0.1)
    ex.begin(10.0)
    assert ex.position(11.0) is None
    assert ex.position(12.1)[:2] == (0, 0)
    assert ex.position(14.1)[:2] == (0, 1)
    assert ex.position(16.1)[:2] == (1, 0)


def test_position_reports_quarters_into_the_measure():
    ex = Exercise(SCORE, 0, 1, QS, tolerance=0.1)
    ex.begin(10.0)
    assert ex.position(13.0)[2] == pytest.approx(2.0)
    assert ex.position(14.5)[2] == pytest.approx(1.0)


def test_tied_note_counts_only_at_selection_start():
    score = make_score([(0, 0.0, 60, 1), (1, 0.0, 60, 1)])
    tied = Score(notes=[score.notes[0], score.notes[1].__class__(**{**score.notes[1].to_dict(), "tied": True})],
                 measure_starts=score.measure_starts, measure_lengths=score.measure_lengths, beats=4, beat_type=4)
    assert [n.measure for n in Exercise(tied, 0, 1, QS, tolerance=0.1).notes] == [0]
    assert [n.measure for n in Exercise(tied, 1, 1, QS, tolerance=0.1).notes] == [1]


def test_unison_in_both_hands_is_one_expected_note():
    score = make_score([(0, 0.0, 60, 1), (0, 0.0, 60, 2)])
    assert len(Exercise(score, 0, 0, QS, tolerance=0.1).notes) == 1
    assert len(Exercise(score, 0, 0, QS, tolerance=0.1, hands="left").notes) == 1


def test_extra_note_is_counted_in_the_pass_being_played():
    ex = run(loop=True)  # passes are 2 s long starting at 12
    ex.on_note(15.6, 90)  # inside pass 1, far from any expected note
    assert ex.passes[1].stats.extra == 1
    assert 2 not in ex.passes or ex.passes[2].stats.extra == 0
