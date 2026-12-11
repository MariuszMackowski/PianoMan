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
