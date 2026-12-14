from datetime import date, datetime

import pytest

from app.activity import GAP_SECONDS, ActivityLog, validate_goals


class Clock:
    def __init__(self, start):
        self.now = datetime.fromisoformat(start).timestamp()

    def __call__(self):
        return self.now


def play(log, clock, *gaps):
    """A key press now, then one after each gap (seconds)."""
    log.note_played()
    for gap in gaps:
        clock.now += gap
        log.note_played()


@pytest.fixture
def clock():
    return Clock("2026-12-14 18:00")


@pytest.fixture
def log(tmp_path, clock):
    return ActivityLog(tmp_path / "activity.json", clock)


def test_time_between_key_presses_counts(log, clock):
    play(log, clock, 30, 30, 40)
    assert log.summary()["today"] == {"date": "2026-12-14", "seconds": 100, "sessions": 1}


def test_long_pause_starts_a_new_session_and_is_not_counted(log, clock):
    play(log, clock, 60, GAP_SECONDS + 1, 20)
    assert log.summary()["today"]["seconds"] == 80 and log.summary()["today"]["sessions"] == 2


def test_practice_survives_a_restart(tmp_path, log, clock):
    play(log, clock, 50)
    log.flush()
    assert ActivityLog(tmp_path / "activity.json", clock).summary()["today"]["seconds"] == 50


def test_week_counts_days_that_reach_the_minimum(log):
    log.set_goals({"weekly_days": {"days": 2, "min_minutes": 20}})
    log.days = {"2026-12-14": {"seconds": 25 * 60, "sessions": 1}, "2026-12-16": {"seconds": 5 * 60, "sessions": 1},
                "2026-12-13": {"seconds": 3600, "sessions": 1}}  # last Sunday: the week before
    summary = log.summary(today=date(2026, 12, 16))
    assert summary["week_days"] == 1 and summary["week_seconds"] == 30 * 60
    assert [d["date"] for d in summary["week"]][0] == "2026-12-14"


def test_streak_counts_days_meeting_the_daily_goal(log):
    log.set_goals({"daily_minutes": 30})
    log.days = {"2026-12-12": {"seconds": 1800}, "2026-12-13": {"seconds": 2000}, "2026-12-11": {"seconds": 60}}
    assert log.summary(today=date(2026, 12, 14))["streak"] == 2  # today not played yet doesn't break it


@pytest.mark.parametrize("goals", [{"daily_minutes": 0}, {"weekly_minutes": "x"}, {"weekly_days": {"days": 8}}, []])
def test_bad_goals_are_refused(goals):
    with pytest.raises(ValueError):
        validate_goals(goals)


def test_old_or_broken_goals_in_the_file_fall_back_to_none(tmp_path, clock):
    (tmp_path / "activity.json").write_text('{"goals": {"daily_minutes": 0}, "days": []}')
    summary = ActivityLog(tmp_path / "activity.json", clock).summary()
    assert summary["goals"]["daily_minutes"] is None and summary["today"]["seconds"] == 0


def test_failed_save_does_not_drop_the_key_press(tmp_path, monkeypatch):
    import asyncio
    from app.hub import Hub
    from app.songs import SongStore
    hub = Hub(SongStore(tmp_path / "songs"))
    monkeypatch.setattr(hub.activity, "save", lambda: (_ for _ in ()).throw(OSError("disk full")))

    asyncio.run(hub._on_bridge_event({"type": "note_on", "note": 60, "vel": 80, "t": 1.0}))

    assert hub.activity.summary()["today"]["sessions"] == 1
