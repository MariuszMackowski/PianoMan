import asyncio
from pathlib import Path

import pytest

from app.notation import to_musicxml
from app.playback import LEGATO, build
from app.score import parse_score

from .test_hub import FakeBrowser, FakeWriter, _hub_with_song


def score_of(body, time="4/4"):
    xml, _ = to_musicxml(f"title: T\ntime: {time}\n{body}")
    return parse_score(xml)


def test_notes_are_timed_from_the_selection_start():
    score = score_of("RH: c4/2 d4/2 | e4/4 f4/4 g4/2")
    plan = build(score, 1, 1, None, 0.5)
    assert [(n[0], n[1]) for n in plan.notes] == [(0, 64), (0.5, 65), (1.0, 67)]
    assert plan.notes[2][2] == pytest.approx(1.0 * LEGATO)
    assert plan.measure_times == [(1, 0)]


def test_tied_notes_sound_as_one():
    score = score_of("RH: c4/1~ | c4/2 d4/2")
    plan = build(score, 0, 1, None, 1.0)
    assert [(n[0], n[1]) for n in plan.notes] == [(0, 60), (6.0, 62)]
    assert plan.notes[0][2] == pytest.approx(6.0 * LEGATO)


def test_hand_filter_keeps_one_staff():
    score = score_of("RH: c4/1\nLH: [c3 c4]/1")
    assert [n[1] for n in build(score, 0, 0, 2, 1.0).notes] == [48, 60]


def test_unison_in_both_hands_sounds_once():
    score = score_of("RH: c4/1\nLH: [c3 c4]/1")
    assert sorted(n[1] for n in build(score, 0, 0, None, 1.0).notes) == [48, 60]


def test_unison_keeps_the_longer_copy_and_its_tie():
    score = score_of("RH: c4/4 d4 e4 f4 | g4/1\nLH: c4/1~ | c4/1")
    plan = build(score, 0, 1, None, 1.0)
    c4 = [n for n in plan.notes if n[1] == 60]
    assert len(c4) == 1 and c4[0][2] == pytest.approx(8.0 * LEGATO)


def test_play_start_sends_notes_at_metronome_tempo(tmp_path):
    hub = _hub_with_song(tmp_path)  # selection: measure 1 of Ode to Joy, E4 E4 F4 G4 in the right hand
    hub.bridge_writer = FakeWriter()
    browser = FakeBrowser()
    hub.browsers.add(browser)

    async def scenario():
        await hub.on_browser_command({"type": "metronome_config", "bpm": 120, "beats": 4})
        await hub.on_browser_command({"type": "play_start", "hands": "right"})
        assert hub.playing
        await hub.on_browser_command({"type": "play_stop"})

    asyncio.run(scenario())
    play = next(c for c in hub.bridge_writer.sent if c["type"] == "play")
    assert [(n[0], n[1]) for n in play["notes"]] == [(0, 64), (0.5, 64), (1.0, 65), (1.5, 67)]
    assert hub.bridge_writer.sent[-1] == {"type": "play_stop"}
    assert hub.playing is False


def test_play_requires_bridge(tmp_path):
    with pytest.raises(ValueError):
        asyncio.run(_hub_with_song(tmp_path).on_browser_command({"type": "play_start"}))
