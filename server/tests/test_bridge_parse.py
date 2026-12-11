import asyncio
import sys
import types
from pathlib import Path

import pytest

# bridge.py runs on the RPi with python-rtmidi; stub it so the pure helpers can be tested here.
sys.modules.setdefault("rtmidi", types.ModuleType("rtmidi"))
BRIDGE_DIR = Path("/bridge") if Path("/bridge").exists() else Path(__file__).resolve().parents[2] / "bridge"
sys.path.insert(0, str(BRIDGE_DIR))
import bridge  # noqa: E402


@pytest.mark.parametrize(
    "message, expected",
    [
        ([0x90, 60, 100], {"type": "note_on", "note": 60, "vel": 100, "ch": 1}),
        ([0x80, 60, 0], {"type": "note_off", "note": 60, "ch": 1}),
        ([0x90, 60, 0], {"type": "note_off", "note": 60, "ch": 1}),
        ([0xB0, 64, 127], {"type": "sustain", "on": True, "ch": 1}),
        ([0xB0, 64, 0], {"type": "sustain", "on": False, "ch": 1}),
        ([0x93, 72, 5], {"type": "note_on", "note": 72, "vel": 5, "ch": 4}),
    ],
)
def test_parse_midi_known_messages(message, expected):
    assert bridge.parse_midi(message) == expected


@pytest.mark.parametrize("message", [[], [0xB0, 1, 64], [0xE0, 0, 64], [0xF8]])
def test_parse_midi_ignores_other_messages(message):
    assert bridge.parse_midi(message) is None


def test_find_port_picks_first_case_insensitive_match():
    ports = ["Midi Through:Midi Through Port-0 14:0",
             "Keystation 61 MK3:Keystation 61 MK3 Keystation 61 24:0",
             "Keystation 61 MK3:Keystation 61 MK3 Keystation 61 24:1"]
    assert bridge.find_port(ports, "keystation") == 1
    assert bridge.find_port(ports, "FLUID") is None


class FakeMidi:
    def __init__(self):
        self.sent = []

    def send(self, message):
        self.sent.append(message)


def _play(notes, wait=0.15, run=None):
    midi, reports = FakeMidi(), []
    player = bridge.Player(midi, reports.append, channel=1)

    async def scenario():
        player.play(notes, run=run, lead=0)
        await asyncio.sleep(wait)

    asyncio.run(scenario())
    return midi.sent, reports


def test_player_plays_notes_in_time_order():
    sent, _ = _play([[0.02, 64, 0.01, 80], [0, 60, 0.05, 80]])
    assert sent == [[0x90, 60, 80], [0x90, 64, 80], [0x80, 64, 0], [0x80, 60, 0]]


def test_player_reports_done_with_run():
    _, reports = _play([[0, 60, 0.01, 80]], run=3)
    assert reports[-1]["type"] == "play_done" and reports[-1]["run"] == 3


def test_overlapping_copies_release_only_after_the_last_one():
    sent, _ = _play([[0, 60, 0.1, 80], [0.02, 60, 0.02, 80]], wait=0.2)
    assert sent == [[0x90, 60, 80], [0x80, 60, 0], [0x90, 60, 80], [0x80, 60, 0]]
    # the second copy's end (0.04 s) is silent: the key is released at 0.1 s


def test_player_stop_silences_sounding_notes():
    midi = FakeMidi()
    player = bridge.Player(midi, lambda _e: None, channel=1)

    async def scenario():
        player.play([[0, 60, 5, 80]], lead=0)
        await asyncio.sleep(0.02)
        player.stop()

    asyncio.run(scenario())
    assert midi.sent == [[0x90, 60, 80], [0x80, 60, 0]]
