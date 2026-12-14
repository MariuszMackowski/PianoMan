"""Practice time from key presses, and the user's practice goals.

Time counts while keys are being played: the gap between two key presses is added when it is
at most GAP_SECONDS; a longer pause ends the session. Days are local calendar days (a gap
across midnight counts on the new day).
"""

import json
import time
from datetime import datetime, timedelta

GAP_SECONDS = 120
SAVE_EVERY_SECONDS = 30
CHART_DAYS = 28
DEFAULT_DAY_MINUTES = 10  # a "day practised" for the days-per-week goal, unless the goal says otherwise
LIMITS = {"daily_minutes": (1, 600), "weekly_minutes": (1, 5000), "days": (1, 7), "min_minutes": (1, 600)}


def _bounded(value, name):
    low, high = LIMITS[name]
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not low <= value <= high:
        raise ValueError(f"{name} must be between {low} and {high}")
    return int(value)


def validate_goals(goals):
    """{"daily_minutes": n|None, "weekly_minutes": n|None, "weekly_days": {"days", "min_minutes"}|None}"""
    if not isinstance(goals, dict):
        raise ValueError("goals must be a JSON object")
    out = {"daily_minutes": None, "weekly_minutes": None, "weekly_days": None}
    for name in ("daily_minutes", "weekly_minutes"):
        if goals.get(name) is not None:
            out[name] = _bounded(goals[name], name)
    days = goals.get("weekly_days")
    if days is not None:
        if not isinstance(days, dict):
            raise ValueError("weekly_days must be a JSON object")
        out["weekly_days"] = {
            "days": _bounded(days.get("days"), "days"),
            "min_minutes": _bounded(days.get("min_minutes", DEFAULT_DAY_MINUTES), "min_minutes"),
        }
    return out


class ActivityLog:
    def __init__(self, path, clock=time.time):
        self.path = path
        self.clock = clock
        data = self._load()
        self.days = data.get("days") if isinstance(data.get("days"), dict) else {}
        try:
            self.goals = validate_goals(data.get("goals") or {})
        except ValueError:  # a hand-edited or older file must not break the start screen
            self.goals = validate_goals({})
        self.last_note = None
        self.saved_at = 0.0
        self.dirty = False

    def _load(self):
        try:
            data = json.loads(self.path.read_text())
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def save(self):
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"days": self.days, "goals": self.goals}, indent=1))
        tmp.replace(self.path)
        self.saved_at = self.clock()
        self.dirty = False

    def flush(self):
        if self.dirty:
            self.save()

    def note_played(self):
        now = self.clock()
        day = self.days.setdefault(datetime.fromtimestamp(now).date().isoformat(), {"seconds": 0, "sessions": 0})
        if self.last_note is not None and 0 <= now - self.last_note <= GAP_SECONDS:
            day["seconds"] = round(day.get("seconds", 0) + now - self.last_note, 1)
        else:  # first key press, or after a pause: a new session
            day["sessions"] = day.get("sessions", 0) + 1
        self.last_note = now
        self.dirty = True
        if now - self.saved_at >= SAVE_EVERY_SECONDS:
            self.save()

    def set_goals(self, goals):
        self.goals = validate_goals(goals)
        self.save()
        return self.goals

    def seconds_on(self, day):
        return self.days.get(day.isoformat(), {}).get("seconds", 0)

    def summary(self, today=None):
        """Everything the home screen shows: today, this week (Mon-Sun), streak, chart, goals."""
        today = today or datetime.fromtimestamp(self.clock()).date()
        monday = today - timedelta(days=today.weekday())
        day_minutes = (self.goals["weekly_days"] or {}).get("min_minutes", DEFAULT_DAY_MINUTES)
        week = [{"date": (monday + timedelta(days=i)).isoformat(), "seconds": self.seconds_on(monday + timedelta(days=i))}
                for i in range(7)]
        return {
            "today": {"date": today.isoformat(), "seconds": self.seconds_on(today),
                      "sessions": self.days.get(today.isoformat(), {}).get("sessions", 0)},
            "week": week,
            "week_seconds": sum(d["seconds"] for d in week),
            "week_days": sum(1 for d in week if d["seconds"] >= day_minutes * 60),
            "streak": self._streak(today),
            "chart": [{"date": (today - timedelta(days=i)).isoformat(), "seconds": self.seconds_on(today - timedelta(days=i))}
                      for i in range(CHART_DAYS - 1, -1, -1)],
            "goals": self.goals,
        }

    def _streak(self, today):
        """Days in a row that met the daily goal (or had any practice without one), up to today;
        today not done yet doesn't break it."""
        need = (self.goals["daily_minutes"] or 0) * 60 or 1
        day = today if self.seconds_on(today) >= need else today - timedelta(days=1)
        count = 0
        while self.seconds_on(day) >= need:
            count += 1
            day -= timedelta(days=1)
        return count
