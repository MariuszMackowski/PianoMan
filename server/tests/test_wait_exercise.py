from app.wait_exercise import WaitExercise
from tests.test_exercise import make_score

# measure 1: C4, then a C-E chord, then G4; measure 2 left hand C3
SCORE = make_score([(0, 0.0, 60, 1), (0, 1.0, 60, 1), (0, 1.0, 64, 1), (0, 2.0, 67, 1), (1, 0.0, 48, 2)])


def marks(updates):
    return [(u["id"], u["result"]) for u in updates if u["type"] == "mark"]


def next_ids(updates):
    return [u["ids"] for u in updates if u["type"] == "next"]


def test_right_note_advances_to_next_step():
    ex = WaitExercise(SCORE, 0, 0)
    updates = ex.on_note(0, 60)
    assert marks(updates) == [(0, "ok")]
    assert next_ids(updates) == [[1, 2]]


def test_chord_needs_all_keys_in_any_order():
    ex = WaitExercise(SCORE, 0, 0)
    ex.on_note(0, 60)
    assert next_ids(ex.on_note(0, 64)) == []          # still waiting for C4 of the chord
    assert next_ids(ex.on_note(0, 60)) == [[3]]


def test_wrong_key_marks_step_red_then_retry():
    ex = WaitExercise(SCORE, 0, 0)
    updates = ex.on_note(0, 62)
    assert marks(updates) == [(0, "wrong")] and updates[-1]["type"] == "extra"
    assert marks(ex.on_note(0, 60)) == [(0, "retry")]
    stats = ex.passes[0].stats
    assert (stats.wrong, stats.retry, stats.extra) == (0, 1, 1)


def test_rekeying_a_finished_chord_note_is_ignored():
    ex = WaitExercise(SCORE, 0, 0)
    ex.on_note(0, 60)
    ex.on_note(0, 64)
    assert ex.on_note(0, 64) == []


def test_pass_done_and_loop_restart():
    ex = WaitExercise(SCORE, 0, 0, loop=True)
    for midi in (60, 60, 64):
        ex.on_note(0, midi)
    updates = ex.on_note(0, 67)
    done = [u for u in updates if u["type"] == "pass_done"][0]["stats"]
    assert (done["ok"], done["total"], done["score"]) == (4, 4, 100)
    assert updates[-1] == {"type": "next", "pass": 1, "ids": [0], "midi": [60], "measure": 0}


def test_without_loop_run_finishes():
    ex = WaitExercise(SCORE, 0, 0, loop=False)
    for midi in (60, 60, 64, 67):
        ex.on_note(0, midi)
    assert ex.finished and ex.on_note(0, 60) == []


def test_hand_filter_applies():
    assert [n.midi for n in WaitExercise(SCORE, 0, 1, hands="left").notes] == [48]
