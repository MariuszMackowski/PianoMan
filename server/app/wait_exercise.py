"""'Wait for me' practice: no tempo, the score only moves on once the right keys are pressed.

Notes that share an onset form one step (a chord); its keys may come in any order.
A wrong key marks the step's remaining notes red and counts as a wrong press; the
step's notes then end up 'retry' instead of 'ok' when they are finally played.
"""
from .exercise import HANDS, Exercise, PassStats, _Pass


class WaitExercise:
    timed = False

    def __init__(self, score, start_measure, end_measure, hands="both", loop=True):
        self.notes = Exercise._expected_notes(score, start_measure, end_measure, HANDS[hands])
        self.start_measure = start_measure
        self.end_measure = end_measure
        self.loop = loop
        self.steps = []
        for note in self.notes:  # notes are sorted by onset
            if self.steps and self.steps[-1][0].onset == note.onset:
                self.steps[-1].append(note)
            else:
                self.steps.append([note])
        self.passes = {}
        self.number = 0
        self.step = 0
        self.step_had_error = False
        self.finished = False
        self._pass(0)

    started = True

    def _pass(self, number):
        if number not in self.passes:
            self.passes[number] = _Pass(PassStats(number=number, total=len(self.notes)))
        return self.passes[number]

    def current_marks(self, number):
        p = self.passes.get(number)
        return dict(p.results) if p else {}

    def next_update(self):
        """Which notes to play now (for highlighting), or None when the run is over."""
        if self.finished:
            return {"type": "next", "pass": self.number, "ids": [], "midi": [], "measure": None}
        p = self.passes[self.number]
        remaining = [n for n in self.steps[self.step] if p.results.get(n.id) in (None, "wrong")]
        return {"type": "next", "pass": self.number, "ids": [n.id for n in remaining],
                "midi": [n.midi for n in remaining], "measure": self.steps[self.step][0].measure}

    def _mark(self, note, result, played):
        p = self.passes[self.number]
        if p.results.get(note.id) == "wrong":
            p.stats.wrong -= 1
        p.results[note.id] = result
        setattr(p.stats, result, getattr(p.stats, result) + 1)
        return {"type": "mark", "pass": self.number, "id": note.id, "result": result, "dt": 0.0, "midi": played}

    def on_note(self, _t, midi):
        if self.finished:
            return []
        p = self.passes[self.number]
        step = self.steps[self.step]
        open_notes = [n for n in step if p.results.get(n.id) in (None, "wrong")]
        match = next((n for n in open_notes if n.midi == midi), None)
        if match is None:
            if any(n.midi == midi for n in step):
                return []  # re-striking a key of this chord that is already done
            p.stats.extra += 1
            self.step_had_error = True
            return [self._mark(n, "wrong", midi) for n in open_notes] + [{"type": "extra", "midi": midi, "t": _t}]
        updates = [self._mark(match, "retry" if self.step_had_error else "ok", midi)]
        if len(open_notes) == 1:
            updates += self._next_step()
        return updates

    def _next_step(self):
        updates = []
        self.step += 1
        self.step_had_error = False
        if self.step == len(self.steps):
            p = self.passes[self.number]
            p.final = True
            updates.append({"type": "pass_done", "stats": p.stats.to_dict()})
            if self.loop:
                self.number += 1
                self.step = 0
                self._pass(self.number)
            else:
                self.finished = True
        updates.append(self.next_update())
        return updates

    def advance(self, _now):
        return []

    def position(self, _t):
        return None
