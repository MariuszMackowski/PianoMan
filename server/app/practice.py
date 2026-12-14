"""Runs a practice exercise inside the hub: wires metronome ticks and key presses
from the bridge into an Exercise and streams the results to browsers."""
import asyncio
import collections
import json
import logging
import time

from .exercise import HANDS, Exercise
from .score import parse_score
from .wait_exercise import WaitExercise

log = logging.getLogger("pianoman.practice")

ADVANCE_SECONDS = 0.1
CLOCK_SAMPLES = 50
HISTORY_IN_MEMORY = 20
MIN_TOLERANCE_MS, MAX_TOLERANCE_MS = 30, 500
MODES = {"timed", "wait"}


def validate_settings(command):
    hands = command.get("hands", "both")
    if hands not in HANDS:
        raise ValueError(f"hands must be one of {sorted(HANDS)}")
    mode = command.get("mode", "timed")
    if mode not in MODES:
        raise ValueError(f"mode must be one of {sorted(MODES)}")
    try:
        tolerance_ms = int(command.get("tolerance_ms", 150))
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError(f"invalid tolerance: {exc}") from exc
    tolerance_ms = min(max(tolerance_ms, MIN_TOLERANCE_MS), MAX_TOLERANCE_MS)
    return {"mode": mode, "hands": hands, "tolerance_ms": tolerance_ms, "loop": bool(command.get("loop", False))}


class Practice:
    def __init__(self, hub, history_path=None):
        self.hub = hub
        self.history_path = history_path
        self.exercise = None
        self.settings = {"mode": "timed", "hands": "both", "tolerance_ms": 150, "loop": False}
        self.song_id = None
        self.waiting_for_downbeat = False
        self.run_id = 0
        self.current_pass = 0
        self.history = collections.deque(maxlen=HISTORY_IN_MEMORY)
        self.clock_samples = collections.deque(maxlen=CLOCK_SAMPLES)
        self.task = None

    # --- clock ----------------------------------------------------------------

    def observe_clock(self, bridge_time):
        """The smallest network delay gives the best bridge-vs-server offset estimate."""
        self.clock_samples.append(bridge_time - time.monotonic())

    def reset_clock(self):
        """The bridge's monotonic clock restarts with the RPi, so old samples are meaningless."""
        self.clock_samples.clear()

    def bridge_now(self):
        if not self.clock_samples:
            return None
        return time.monotonic() + max(self.clock_samples)

    # --- lifecycle --------------------------------------------------------------

    @property
    def active(self):
        return self.exercise is not None

    @property
    def timed(self):
        """Timed runs own the metronome; 'wait for me' runs ignore it."""
        return self.exercise is not None and self.exercise.timed

    @property
    def running(self):
        """Active and not yet finished: the metronome belongs to the exercise."""
        return self.exercise is not None and not self.exercise.finished

    def phase(self):
        if not self.exercise:
            return "off"
        if not self.exercise.timed:
            return "done" if self.exercise.finished else "running"
        if self.waiting_for_downbeat:
            return "waiting"
        if self.exercise.finished:
            return "done"
        now = self.bridge_now()
        if now is not None and self.exercise.in_count_in(now):
            return "countin"
        return "running"

    def summary(self):
        ex = self.exercise
        return {
            "phase": self.phase(),
            "run": self.run_id,
            "settings": self.settings,
            "song_id": self.song_id,
            "range": [ex.start_measure, ex.end_measure] if ex else None,
            "expected": [n.to_dict() for n in ex.notes] if ex else [],
            "pass": self.current_pass,
            "marks": ex.current_marks(self.current_pass) if ex else {},
            "next": ex.next_update() if ex and not ex.timed else None,
            "history": list(self.history),
        }

    def start(self, song, score_path, settings, metronome):
        """Build the exercise. For timed runs the caller (re)starts the metronome so its next tick 0
        is our downbeat; 'wait for me' runs start right away.

        Returns (beats per bar, hands_fallback): a hand with no notes in the selection switches
        to both hands instead of refusing to start, and the caller tells the user."""
        score = parse_score(score_path.read_bytes())
        if not score.notes:
            raise ValueError("the score has no notes to play")
        sel = song.get("selection") or {"start": 0, "end": len(score.measure_starts) - 1}
        end = min(sel["end"], len(score.measure_starts) - 1)
        exercise = self._build(score, sel["start"], end, settings, metronome)
        hands_fallback = not exercise.notes and settings["hands"] != "both"
        if hands_fallback:
            settings = {**settings, "hands": "both"}
            exercise = self._build(score, sel["start"], end, settings, metronome)
        if not exercise.notes:
            raise ValueError("no notes in the selected measures" if hands_fallback or settings["hands"] == "both"
                             else "no notes for this hand in the selected measures")
        self.settings = settings
        self.song_id = song["id"]
        self.exercise = exercise
        self.waiting_for_downbeat = exercise.timed
        self.run_id += 1
        self.current_pass = 0
        self._score_meta = {"bpm": metronome["bpm"] if exercise.timed else None, "title": song["title"]}
        if self.task is None or self.task.done():
            self.task = asyncio.ensure_future(self._advance_loop())
        return score.beats, hands_fallback

    @staticmethod
    def _build(score, start, end, settings, metronome):
        if settings["mode"] == "wait":
            return WaitExercise(score, start, end, hands=settings["hands"], loop=settings["loop"])
        quarter_seconds = 60.0 / metronome["bpm"] * score.beat_type / 4
        return Exercise(score, start, end, quarter_seconds, tolerance=settings["tolerance_ms"] / 1000,
                        hands=settings["hands"], loop=settings["loop"])

    def stop(self):
        self.exercise = None
        self.waiting_for_downbeat = False
        if self.task:
            self.task.cancel()
            self.task = None

    # --- bridge events ------------------------------------------------------------

    def on_tick(self, event):
        """Anchor on the first downbeat and annotate the tick with the current measure."""
        ex = self.exercise
        if not ex or not ex.timed:
            return
        # Bridges that echo the run id let us ignore tick 0 of an earlier, superseded start.
        same_run = event.get("run", self.run_id) == self.run_id
        if self.waiting_for_downbeat and event.get("n") == 0 and same_run:
            ex.begin(float(event["t"]))
            self.waiting_for_downbeat = False
        position = ex.position(float(event["t"])) if ex.started else None
        if position:
            event["pass"], event["measure"], event["offset"] = position
            event["qs"] = ex.qs  # with the offset, lets the page move a play line between ticks
        event["phase"] = self.phase()

    def on_note(self, event):
        if not self.exercise or self.waiting_for_downbeat:
            return []
        return self._track(self.exercise.on_note(float(event["t"]), int(event["note"])))

    async def _advance_loop(self):
        try:
            while True:
                await asyncio.sleep(ADVANCE_SECONDS)
                now = self.bridge_now()
                exercise = self.exercise
                if exercise and now is not None:
                    updates = self._track(exercise.advance(now))
                    for update in updates:
                        if self.exercise is not exercise:
                            break  # restarted while broadcasting: drop the old run's results
                        await self.hub.broadcast(update)
                    if self.exercise is exercise and exercise.finished and updates:
                        await self.hub.on_practice_finished()
        except asyncio.CancelledError:
            pass
        except Exception:
            log.exception("practice loop crashed")

    def _track(self, updates):
        for update in updates:
            if update["type"] in ("mark", "next"):
                self.current_pass = max(self.current_pass, update["pass"])
            elif update["type"] == "pass_done":
                update["entry"] = self._record(update["stats"])
        return updates

    def _record(self, stats):
        entry = {
            "at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "song_id": self.song_id,
            "title": self._score_meta["title"],
            "range": [self.exercise.start_measure, self.exercise.end_measure],
            "bpm": self._score_meta["bpm"],
            **self.settings,
            **stats,
        }
        self.history.appendleft(entry)
        if self.history_path:
            try:
                with open(self.history_path, "a", encoding="utf-8") as f:
                    f.write(json.dumps(entry, ensure_ascii=False) + "\n")
            except OSError as exc:
                log.warning("Could not write history: %s", exc)
        return entry
