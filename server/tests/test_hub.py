import asyncio
import json

import pytest

from app.hub import Hub, validate_metronome


class FakeBrowser:
    def __init__(self):
        self.messages = []

    async def send_text(self, data):
        self.messages.append(json.loads(data))


def test_validate_metronome_clamps_values():
    cmd = validate_metronome({"type": "metronome_start", "bpm": 999, "beats": 3, "volume": 500})
    assert cmd == {"type": "metronome_start", "bpm": 300.0, "beats": 3, "volume": 127}


@pytest.mark.parametrize("bad", [{"bpm": "nan"}, {"bpm": 80, "beats": 13}, {}])
def test_validate_metronome_rejects_bad_values(bad):
    with pytest.raises(ValueError):
        validate_metronome({"type": "metronome_start", **bad})


@pytest.mark.parametrize("command", [{"type": "shutdown"}, [], "x"])
def test_invalid_browser_command_is_rejected(command):
    with pytest.raises(ValueError):
        asyncio.run(Hub().on_browser_command(command))


def test_metronome_not_marked_running_without_bridge():
    hub = Hub()
    asyncio.run(hub.on_browser_command({"type": "metronome_start", "bpm": 80, "beats": 4}))
    assert hub.metronome["running"] is False


async def _bridge_session(hub, lines):
    """Run the hub's TCP endpoint, connect a fake bridge, send lines, return what the bridge received."""
    server = await asyncio.start_server(hub.handle_bridge, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    await asyncio.sleep(0.05)
    for line in lines:
        writer.write((json.dumps(line) + "\n").encode())
    await writer.drain()
    await asyncio.sleep(0.05)
    await hub.on_browser_command({"type": "metronome_start", "bpm": 90, "beats": 3})
    received = json.loads(await asyncio.wait_for(reader.readline(), 1))
    writer.close()
    await asyncio.sleep(0.05)
    server.close()
    return received


def test_bridge_events_reach_browsers_and_commands_reach_bridge():
    hub = Hub()
    browser = FakeBrowser()
    hub.browsers.add(browser)
    lines = [
        {"type": "status", "midi_in": "Keystation", "midi_out": "FLUID"},
        {"type": "note_on", "note": 60, "vel": 80, "t": 1.0},
        {"type": "ping", "t": 1.5},
    ]
    received = asyncio.run(_bridge_session(hub, lines))

    assert received == {"type": "metronome_start", "bpm": 90.0, "beats": 3, "volume": 90, "run": 0}
    kinds = [m["type"] for m in browser.messages]
    assert "ping" not in kinds
    assert {"type": "note_on", "note": 60, "vel": 80, "t": 1.0} in browser.messages
    assert browser.messages[-1]["status"]["bridge"] is False  # disconnect is announced


def test_metronome_config_updates_settings_without_starting():
    hub = Hub()
    asyncio.run(hub.on_browser_command({"type": "metronome_config", "bpm": 66, "beats": 3}))
    assert hub.metronome == {"running": False, "bpm": 66.0, "beats": 3, "volume": 90}


def test_select_song_and_selection_are_broadcast(tmp_path):
    from pathlib import Path
    from app.songs import SongStore
    store = SongStore(tmp_path)
    song = store.add((Path(__file__).parent / "fixtures" / "ode_to_joy.musicxml").read_bytes(), "ode.musicxml")
    hub = Hub(store)
    browser = FakeBrowser()
    hub.browsers.add(browser)

    asyncio.run(hub.on_browser_command({"type": "select_song", "id": song["id"]}))
    asyncio.run(hub.on_browser_command({"type": "set_selection", "selection": {"start": 1, "end": 3}}))

    last = browser.messages[-1]
    assert last["song"]["id"] == song["id"]
    assert last["song"]["selection"] == {"start": 1, "end": 3}


def test_select_unknown_song_is_rejected():
    with pytest.raises(ValueError):
        asyncio.run(Hub().on_browser_command({"type": "select_song", "id": "nope"}))


def test_infinite_selection_is_rejected_as_value_error(tmp_path):
    from pathlib import Path
    from app.songs import SongStore
    store = SongStore(tmp_path)
    song = store.add((Path(__file__).parent / "fixtures" / "ode_to_joy.musicxml").read_bytes(), "ode.musicxml")
    hub = Hub(store)
    asyncio.run(hub.on_browser_command({"type": "select_song", "id": song["id"]}))
    with pytest.raises(ValueError):
        asyncio.run(hub.on_browser_command({"type": "set_selection", "selection": {"start": float("inf"), "end": 0}}))


class FakeWriter:
    def __init__(self):
        self.sent = []

    def write(self, data):
        self.sent.append(json.loads(data))

    async def drain(self):
        pass

    def close(self):
        pass


def _hub_with_song(tmp_path):
    from pathlib import Path
    from app.songs import SongStore
    store = SongStore(tmp_path / "songs")
    song = store.add((Path(__file__).parent / "fixtures" / "ode_to_joy.musicxml").read_bytes(), "ode.musicxml")
    store.set_selection(song["id"], {"start": 0, "end": 0})
    hub = Hub(store)
    hub.song_id = song["id"]
    return hub


def test_practice_start_requires_bridge(tmp_path):
    with pytest.raises(ValueError):
        asyncio.run(_hub_with_song(tmp_path).on_browser_command({"type": "practice_start"}))


def test_practice_scores_note_played_on_time(tmp_path):
    import time
    hub = _hub_with_song(tmp_path)
    hub.bridge_writer = FakeWriter()
    browser = FakeBrowser()
    hub.browsers.add(browser)

    async def scenario():
        await hub.on_browser_command({"type": "metronome_config", "bpm": 120, "beats": 4})
        await hub.on_browser_command({"type": "practice_start", "hands": "right", "tolerance_ms": 100})
        downbeat = time.monotonic()
        await hub._on_bridge_event({"type": "tick", "beat": 0, "n": 0, "t": downbeat, "bpm": 120})
        # count-in is one 4/4 bar = 2 s at 120 BPM, first note (E4) right after it
        await hub._on_bridge_event({"type": "note_on", "note": 64, "vel": 80, "t": downbeat + 2.02})
        hub.practice.stop()

    asyncio.run(scenario())
    assert hub.bridge_writer.sent[-1] == {"type": "metronome_start", "bpm": 120.0, "beats": 4, "volume": 90, "run": 1}
    marks = [m for m in browser.messages if m["type"] == "mark"]
    assert [(m["id"], m["result"]) for m in marks] == [(0, "ok")]
    assert (tmp_path / "history.jsonl").exists() is False  # no pass finished yet


def test_finished_wait_run_broadcasts_done_state(tmp_path):
    import time
    hub = _hub_with_song(tmp_path)  # selection: measure 1 = E4 E4 F4 G4
    hub.bridge_writer = FakeWriter()
    browser = FakeBrowser()
    hub.browsers.add(browser)

    async def scenario():
        await hub.on_browser_command({"type": "practice_start", "mode": "wait", "loop": False})
        for midi in (64, 64, 65, 67):
            await hub._on_bridge_event({"type": "note_on", "note": midi, "vel": 80, "t": time.monotonic()})
        hub.practice.stop()

    asyncio.run(scenario())
    assert browser.messages[-1]["type"] == "state"
    assert browser.messages[-1]["practice"]["phase"] == "done"
    assert not any(m.get("type") == "metronome_start" for m in hub.bridge_writer.sent)


def test_hand_without_notes_falls_back_to_both_hands(tmp_path):
    hub = _hub_with_song(tmp_path)  # the melody is all in the right hand
    hub.bridge_writer = FakeWriter()

    async def scenario():
        reply = await hub.on_browser_command({"type": "practice_start", "hands": "left"})
        hub.practice.stop()
        return reply

    reply = asyncio.run(scenario())
    assert reply == {"type": "notice", "message": "hands switched to both"}
    assert hub.practice.settings["hands"] == "both"


def test_practice_plays_once_unless_asked_to_loop(tmp_path):
    hub = _hub_with_song(tmp_path)
    hub.bridge_writer = FakeWriter()

    async def scenario():
        await hub.on_browser_command({"type": "practice_start"})
        hub.practice.stop()

    asyncio.run(scenario())
    assert hub.practice.settings["loop"] is False
