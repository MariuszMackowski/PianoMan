"""Live scoring of a practice run: matches played notes to expected ones by pitch and time.

All times are seconds on the bridge (RPi) clock, the same clock as the metronome
ticks, so no clock synchronisation is involved. The run starts on a metronome
downbeat, counts in, then repeats the selected measures as passes; every pass
spans whole bars so the loop stays aligned with the metronome.
"""
import math
from dataclasses import dataclass, field

HANDS = {"both": None, "right": 1, "left": 2}
WINDOW_FACTOR = 2.5        # how far beyond the tolerance a note still counts as "the same note, off time"
MAX_WINDOW_SECONDS = 1.0
TIMING_SCORE = 0.5         # an off-time hit is worth half a clean hit


@dataclass
class PassStats:
    number: int
    total: int
    ok: int = 0
    early: int = 0
    late: int = 0
    wrong: int = 0
    missed: int = 0
    extra: int = 0
    retry: int = 0   # wait mode: right note found after a wrong press

    @property
    def score(self):
        if not self.total:
            return 0
        return round(100 * (self.ok + TIMING_SCORE * (self.early + self.late + self.retry)) / self.total)

    def to_dict(self):
        return {**self.__dict__, "score": self.score}


@dataclass
class _Pass:
    stats: PassStats
    results: dict = field(default_factory=dict)  # note id -> result
    final: bool = False


class Exercise:
    timed = True

    def __init__(self, score, start_measure, end_measure, quarter_seconds,
                 tolerance, hands="both", loop=True, count_in_bars=1):
        self.notes = self._expected_notes(score, start_measure, end_measure, HANDS[hands])
        self.start_measure = start_measure
        self.end_measure = end_measure
        self.range_start = score.measure_starts[start_measure]
        range_end = score.measure_starts[end_measure] + score.measure_lengths[end_measure]
        bar = score.bar_length
        # A pickup bar is shorter than a full bar: its notes start late within the first full bar.
        self.pickup_shift = max(0.0, bar - score.measure_lengths[start_measure])
        bars = max(1, math.ceil((self.pickup_shift + range_end - self.range_start) / bar - 1e-9))
        self.qs = quarter_seconds
        self.period = bars * bar * quarter_seconds
        self.count_in = count_in_bars * bar * quarter_seconds
        self.tolerance = tolerance
        self.window = min(MAX_WINDOW_SECONDS, tolerance * WINDOW_FACTOR)
        self.loop = loop
        self.measure_starts = score.measure_starts
        self.t0 = None  # time of the first note position of pass 0
        self.passes = {}

    @staticmethod
    def _expected_notes(score, start_measure, end_measure, staff):
        """Notes to strike: tied-over notes count only where the selection begins with them,
        and a unison written in both hands is one key press."""
        first_onset = score.measure_starts[start_measure]
        chosen, seen = [], set()
        for n in score.notes:
            if not start_measure <= n.measure <= end_measure or (staff is not None and n.staff != staff):
                continue
            if n.tied and n.onset != first_onset:
                continue
            if (n.onset, n.midi) in seen:
                continue
            seen.add((n.onset, n.midi))
            chosen.append(n)
        return chosen

    # --- timeline ---------------------------------------------------------

    def begin(self, downbeat):
        """Anchor the run on a metronome downbeat; the count-in follows it."""
        self.t0 = downbeat + self.count_in + self.pickup_shift * self.qs

    @property
    def started(self):
        return self.t0 is not None

    def in_count_in(self, t):
        return t < self.t0 - self.pickup_shift * self.qs

    def expected_time(self, note, number):
        return self.t0 + number * self.period + (note.onset - self.range_start) * self.qs

    def pass_end(self, number):
        return self.t0 + (number + 1) * self.period - self.pickup_shift * self.qs

    def position(self, t):
        """(pass number, measure index, quarters into that measure) at time t,
        or None during the count-in / after the end."""
        if not self.started or t < self.t0 - self.pickup_shift * self.qs:
            return None
        number = int((t - self.t0 + self.pickup_shift * self.qs) // self.period)
        if not self.loop and number > 0:
            return None
        q = self.range_start + (t - self.t0 - number * self.period) / self.qs
        measure = self.start_measure
        for i in range(self.start_measure, self.end_measure + 1):
            if self.measure_starts[i] <= q:
                measure = i
        return number, measure, q - self.measure_starts[measure]

    def _pass(self, number):
        if number not in self.passes:
            self.passes[number] = _Pass(PassStats(number=number, total=len(self.notes)))
        return self.passes[number]

    def _pass_at(self, t):
        number = max(0, math.floor((t - self.t0 + self.pickup_shift * self.qs) / self.period))
        return number if self.loop or number == 0 else None

    def _candidate_passes(self, t):
        base = math.floor((t - self.t0) / self.period)
        return [k for k in (base - 1, base, base + 1) if k >= 0 and (self.loop or k == 0)]

    # --- events -------------------------------------------------------------

    def on_note(self, t, midi):
        """Score one key press. Returns the updates to show (marks and/or an extra note)."""
        if not self.started:
            return []
        best = self._closest(t, lambda n, k, res: n.midi == midi and res in (None, "wrong"))
        if best:
            note, number, dt = best
            result = "ok" if abs(dt) <= self.tolerance else ("early" if dt < 0 else "late")
            return [self._mark(number, note, result, dt, midi)]
        updates = [{"type": "extra", "midi": midi, "t": t}]
        nearby = self._closest(t, lambda n, k, res: res is None)
        if nearby:
            note, number, dt = nearby
            updates.insert(0, self._mark(number, note, "wrong", dt, midi))
        else:
            number = self._pass_at(t)
            target = self._pass(number) if number is not None else None
            if target and not target.final:
                target.stats.extra += 1
        return updates

    def _closest(self, t, accept):
        """The unfinished expected note nearest to t within the window that `accept` allows."""
        best = None
        for number in self._candidate_passes(t):
            p = self._pass(number)
            if p.final:
                continue
            for note in self.notes:
                dt = t - self.expected_time(note, number)
                if abs(dt) <= self.window and accept(note, number, p.results.get(note.id)):
                    if best is None or abs(dt) < abs(best[2]):
                        best = (note, number, dt)
        return best

    def _mark(self, number, note, result, dt, played):
        p = self._pass(number)
        previous = p.results.get(note.id)
        if previous == "wrong":
            p.stats.wrong -= 1
        p.results[note.id] = result
        setattr(p.stats, result, getattr(p.stats, result) + 1)
        return {"type": "mark", "pass": number, "id": note.id, "result": result,
                "dt": round(dt, 3), "midi": played}

    def advance(self, now):
        """Mark notes whose window has passed as missed and close finished passes."""
        if not self.started:
            return []
        updates = []
        last = math.floor((now - self.t0) / self.period)
        for number in range(0, last + 1):
            if not self.loop and number > 0:
                break
            p = self._pass(number)
            if p.final:
                continue
            for note in self.notes:
                if note.id not in p.results and self.expected_time(note, number) + self.window < now:
                    updates.append(self._mark(number, note, "missed", 0.0, None))
            if self.pass_end(number) + self.window < now:
                p.final = True
                updates.append({"type": "pass_done", "stats": p.stats.to_dict()})
        return updates

    @property
    def finished(self):
        return not self.loop and 0 in self.passes and self.passes[0].final

    def current_marks(self, number):
        p = self.passes.get(number)
        return dict(p.results) if p else {}
