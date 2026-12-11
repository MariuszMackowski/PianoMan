#!/usr/bin/env python3
"""Pianoman bridge: forwards MIDI keyboard events from the Raspberry Pi to the
Pianoman server, and plays metronome clicks and whole scores ("listen") on the
local FluidSynth.

All timestamps (notes and metronome ticks) come from this machine's monotonic
clock, so the server can compare them without any clock synchronisation.

Protocol: newline-delimited JSON over TCP; the bridge connects to the server.
Requires: python-rtmidi (pip3 install python-rtmidi), Python 3.9+.
"""
import argparse
import asyncio
import json
import logging
import math
import time

import rtmidi

log = logging.getLogger("bridge")

PORT_POLL_SECONDS = 2.0
PING_SECONDS = 5.0
RECONNECT_MAX_SECONDS = 10.0
CLICK_LENGTH_SECONDS = 0.05
PLAY_LEAD_SECONDS = 0.3
MAX_LINE_BYTES = 1 << 20  # a "play" command carries the whole score


def parse_midi(message):
    """Translate a raw MIDI message into a bridge event dict, or None to ignore it."""
    if not message:
        return None
    status = message[0] & 0xF0
    channel = (message[0] & 0x0F) + 1
    if status == 0x90 and len(message) >= 3 and message[2] > 0:
        return {"type": "note_on", "note": message[1], "vel": message[2], "ch": channel}
    if status == 0x80 or (status == 0x90 and len(message) >= 3):
        return {"type": "note_off", "note": message[1], "ch": channel}
    if status == 0xB0 and len(message) >= 3 and message[1] == 64:
        return {"type": "sustain", "on": message[2] >= 64, "ch": channel}
    return None


def find_port(ports, match):
    """Return the index of the first port whose name contains `match` (case-insensitive)."""
    match = match.lower()
    for index, name in enumerate(ports):
        if match in name.lower():
            return index
    return None


class Midi:
    """Keeps the keyboard input and synth output open, reopening them when devices come back."""

    def __init__(self, in_match, out_match, on_event):
        self.in_match = in_match
        self.out_match = out_match
        self.on_event = on_event
        self.midi_in = rtmidi.MidiIn(name="pianoman-bridge")
        self.midi_out = rtmidi.MidiOut(name="pianoman-bridge")
        self.in_name = None
        self.out_name = None

    def _callback(self, event, _data):
        now = time.monotonic()
        parsed = parse_midi(event[0])
        if parsed:
            parsed["t"] = now
            self.on_event(parsed)

    def refresh(self):
        """Open missing ports and drop ones whose device disappeared. Returns True if anything changed."""
        before = (self.in_name, self.out_name)
        self.in_name = self._refresh_port(self.midi_in, self.in_name, self.in_match, is_input=True)
        self.out_name = self._refresh_port(self.midi_out, self.out_name, self.out_match, is_input=False)
        return before != (self.in_name, self.out_name)

    def _refresh_port(self, port, current, match, is_input):
        ports = port.get_ports()
        if current and current in ports:
            return current
        if current:
            log.warning("MIDI port gone: %s", current)
            if is_input:
                port.cancel_callback()
            port.close_port()
        index = find_port(ports, match)
        if index is None:
            return None
        port.open_port(index, name="pianoman")
        if is_input:
            port.set_callback(self._callback)
        log.info("MIDI port open: %s", ports[index])
        return ports[index]

    def send(self, message):
        if self.out_name:
            self.midi_out.send_message(message)


class Metronome:
    """Plays clicks on the synth with the local clock and reports each tick's time."""

    def __init__(self, midi, report, channel, accent_note, beat_note):
        self.midi = midi
        self.report = report
        self.status_on = 0x90 | (channel - 1)
        self.status_off = 0x80 | (channel - 1)
        self.accent_note = accent_note
        self.beat_note = beat_note
        self.volume = 90
        self.task = None

    def start(self, bpm, beats, volume, run=None):
        """`run` is echoed in every tick so the server can tell this start from an earlier one."""
        self.stop()
        self.volume = int(volume)
        self.task = asyncio.ensure_future(self._run(float(bpm), int(beats), run))

    def set_volume(self, volume):
        """Change loudness without restarting, so the click grid keeps its phase."""
        self.volume = int(volume)

    def stop(self):
        if self.task:
            self.task.cancel()
            self.task = None

    async def _run(self, bpm, beats, run):
        interval = 60.0 / bpm
        start = time.monotonic() + 0.1
        n = 0
        while True:
            target = start + n * interval
            await asyncio.sleep(max(0.0, target - time.monotonic()))
            beat = n % beats if beats > 0 else 0
            note = self.accent_note if beat == 0 and beats > 1 else self.beat_note
            self.midi.send([self.status_on, note, self.volume])
            self.report({"type": "tick", "beat": beat, "n": n, "t": target, "bpm": bpm, "run": run})
            asyncio.get_event_loop().call_later(
                CLICK_LENGTH_SECONDS, self.midi.send, [self.status_off, note, 0]
            )
            n += 1


class Player:
    """Plays a list of timed notes on the synth; stopping silences every sounding note."""

    def __init__(self, midi, report, channel):
        self.midi = midi
        self.report = report
        self.status_on = 0x90 | (channel - 1)
        self.status_off = 0x80 | (channel - 1)
        self.task = None
        self.sounding = {}  # note -> number of overlapping copies still held

    def play(self, notes, run=None, lead=PLAY_LEAD_SECONDS):
        """`notes` are [start_s, midi, duration_s, velocity] relative to the start, `lead` s from now."""
        self.stop()
        lead = float(lead)
        if not 0 <= lead <= 5:
            raise ValueError("bad lead time")
        events = []
        for start, note, duration, velocity in notes:
            start, duration = float(start), float(duration)
            if not all(math.isfinite(x) for x in (start, duration, float(note), float(velocity))):
                raise ValueError("bad note")
            note, velocity = int(note), min(max(int(velocity), 1), 127)
            if not 0 <= note <= 127:
                raise ValueError("bad note")
            events.append((start + duration, 0, note, 0))   # note-offs sort first at equal times
            events.append((start, 1, note, velocity))
        events.sort()
        self.task = asyncio.ensure_future(self._run(events, run, lead))

    def stop(self):
        if self.task:
            self.task.cancel()
            self.task = None
        for note in self.sounding:
            self.midi.send([self.status_off, note, 0])
        self.sounding.clear()

    async def _run(self, events, run, lead):
        start = time.monotonic() + lead
        for at, is_on, note, velocity in events:
            await asyncio.sleep(max(0.0, start + at - time.monotonic()))
            held = self.sounding.get(note, 0)
            if is_on:
                if held:  # one synth key per pitch: restrike it, and release only when the last copy ends
                    self.midi.send([self.status_off, note, 0])
                self.midi.send([self.status_on, note, velocity])
                self.sounding[note] = held + 1
            elif held == 1:
                self.midi.send([self.status_off, note, 0])
                del self.sounding[note]
            elif held:
                self.sounding[note] = held - 1
        self.task = None
        self.report({"type": "play_done", "run": run, "t": time.monotonic()})


class Bridge:
    def __init__(self, args):
        self.args = args
        self.loop = None
        self.queue = None
        self.midi = None
        self.metronome = None
        self.player = None

    def emit(self, event):
        """Thread-safe: queue an event for the server (called from the rtmidi thread too)."""
        self.loop.call_soon_threadsafe(self._enqueue, event)

    def _enqueue(self, event):
        if self.queue.full():
            self.queue.get_nowait()  # offline for long: keep only the newest events
        self.queue.put_nowait(event)

    def status_event(self):
        return {
            "type": "status",
            "midi_in": self.midi.in_name,
            "midi_out": self.midi.out_name,
            "t": time.monotonic(),
        }

    async def run(self):
        self.loop = asyncio.get_event_loop()
        self.queue = asyncio.Queue(maxsize=1000)
        self.midi = Midi(self.args.midi_in, self.args.midi_out, self.emit)
        self.metronome = Metronome(
            self.midi, self.emit, self.args.click_channel, self.args.click_accent, self.args.click_beat
        )
        self.player = Player(self.midi, self.emit, self.args.play_channel)
        asyncio.ensure_future(self._watch_ports())
        self.reconnect_delay = 1.0
        while True:
            try:
                await self._session()
            except (OSError, asyncio.IncompleteReadError, ConnectionError) as exc:
                log.warning("Server connection lost: %s", exc)
            self.metronome.stop()
            await asyncio.sleep(self.reconnect_delay)
            self.reconnect_delay = min(self.reconnect_delay * 2, RECONNECT_MAX_SECONDS)

    async def _watch_ports(self):
        while True:
            try:
                if self.midi.refresh():
                    self.emit(self.status_event())
            except Exception:  # a flaky USB device must not kill the bridge
                log.exception("MIDI port refresh failed")
            await asyncio.sleep(PORT_POLL_SECONDS)

    async def _session(self):
        reader, writer = await asyncio.open_connection(self.args.host, self.args.port, limit=MAX_LINE_BYTES)
        self.reconnect_delay = 1.0
        log.info("Connected to %s:%s", self.args.host, self.args.port)
        # Drop events queued while offline: stale notes are useless for live feedback.
        while not self.queue.empty():
            self.queue.get_nowait()
        self.emit({"type": "hello", "version": 1, "t": time.monotonic()})
        self.emit(self.status_event())
        tasks = [
            asyncio.ensure_future(self._send_loop(writer)),
            asyncio.ensure_future(self._receive_loop(reader)),
            asyncio.ensure_future(self._ping_loop()),
        ]
        try:
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                task.result()
        finally:
            for task in tasks:
                task.cancel()
            self.player.stop()  # the server can no longer stop it
            writer.close()

    async def _send_loop(self, writer):
        while True:
            event = await self.queue.get()
            writer.write((json.dumps(event) + "\n").encode())
            await writer.drain()

    async def _receive_loop(self, reader):
        while True:
            line = await reader.readline()
            if not line:
                raise ConnectionError("server closed the connection")
            try:
                self._handle_command(json.loads(line))
            except (ValueError, KeyError, TypeError, OverflowError) as exc:
                log.warning("Bad command %r: %s", line[:200], exc)

    async def _ping_loop(self):
        while True:
            await asyncio.sleep(PING_SECONDS)
            self.emit({"type": "ping", "t": time.monotonic()})

    def _handle_command(self, command):
        kind = command["type"]
        if kind == "metronome_start":
            bpm = float(command["bpm"])
            if not math.isfinite(bpm):
                raise ValueError("bpm must be finite")
            bpm = min(max(bpm, 20.0), 300.0)
            beats = min(max(int(command.get("beats", 4)), 1), 16)
            volume = min(max(int(command.get("volume", 90)), 1), 127)
            self.metronome.start(bpm, beats, volume, command.get("run"))
        elif kind == "metronome_volume":
            self.metronome.set_volume(min(max(int(command["volume"]), 1), 127))
        elif kind == "metronome_stop":
            self.metronome.stop()
        elif kind == "play":
            self.player.play(command["notes"], command.get("run"), command.get("lead", PLAY_LEAD_SECONDS))
        elif kind == "play_stop":
            self.player.stop()
        elif kind == "status_request":
            self.emit(self.status_event())


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--host", required=True, help="Pianoman server host (Tailscale IP or name)")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--midi-in", default="Keystation", help="substring of the keyboard port name")
    parser.add_argument("--midi-out", default="FLUID Synth", help="substring of the synth port name")
    parser.add_argument("--click-channel", type=int, default=10, help="MIDI channel for clicks (10 = GM drums)")
    parser.add_argument("--click-accent", type=int, default=76, help="note for the first beat (76 = high wood block)")
    parser.add_argument("--click-beat", type=int, default=77, help="note for other beats (77 = low wood block)")
    parser.add_argument("--play-channel", type=int, default=1, help="MIDI channel for playing scores (1 = piano)")
    parser.add_argument("-v", "--verbose", action="store_true")
    args = parser.parse_args()
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )
    asyncio.run(Bridge(args).run())


if __name__ == "__main__":
    main()
