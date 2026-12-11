"""Routes messages between the single RPi bridge and any number of browsers."""
import asyncio
import json
import logging
import math

from .practice import Practice, validate_settings

log = logging.getLogger("pianoman.hub")

BRIDGE_TIMEOUT_SECONDS = 15.0
ALLOWED_BEATS = set(range(1, 13))


def validate_metronome(command):
    """Clamp a browser metronome command to sane values; raises ValueError on bad input."""
    kind = command.get("type")
    if kind == "metronome_stop":
        return {"type": "metronome_stop"}
    try:
        bpm = float(command["bpm"])
        beats = int(command.get("beats", 4))
        volume = int(command.get("volume", 90))
    except (KeyError, TypeError, ValueError, OverflowError) as exc:
        raise ValueError(f"invalid metronome command: {exc}") from exc
    if not math.isfinite(bpm):
        raise ValueError("bpm must be a finite number")
    if beats not in ALLOWED_BEATS:
        raise ValueError(f"beats must be one of {sorted(ALLOWED_BEATS)}")
    return {
        "type": kind,
        "bpm": min(max(bpm, 20.0), 300.0),
        "beats": beats,
        "volume": min(max(volume, 1), 127),
    }


class Hub:
    def __init__(self, store=None, catalog=None):
        self.store = store
        self.catalog = catalog or {}
        self.song_id = None
        self.browsers = set()
        self.bridge_writer = None
        self.status = {"bridge": False, "midi_in": None, "midi_out": None}
        self.metronome = {"running": False, "bpm": 80, "beats": 4, "volume": 90}
        history = store.dir.parent / "history.jsonl" if store else None
        self.practice = Practice(self, history)

    def snapshot(self):
        return {
            "type": "state",
            "status": self.status,
            "metronome": self.metronome,
            "songs": self.store.list() if self.store else [],
            "song": self.store.get(self.song_id) if self.store and self.song_id else None,
            "practice": self.practice.summary(),
        }

    async def broadcast(self, message):
        data = json.dumps(message)
        dead = []
        for ws in list(self.browsers):  # browsers may join or leave while we await
            try:
                await ws.send_text(data)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.browsers.discard(ws)

    # --- bridge side -------------------------------------------------------

    async def handle_bridge(self, reader, writer):
        peer = writer.get_extra_info("peername")
        if self.bridge_writer:
            log.info("New bridge %s replaces the previous one", peer)
            self.bridge_writer.close()
        self.bridge_writer = writer
        self.practice.reset_clock()
        log.info("Bridge connected: %s", peer)
        self.status["bridge"] = True
        try:
            await self.broadcast(self.snapshot())
            if self.metronome["running"]:
                await self._send_bridge(self._metronome_command())
            while True:
                line = await asyncio.wait_for(reader.readline(), BRIDGE_TIMEOUT_SECONDS)
                if not line:
                    break
                try:
                    await self._on_bridge_event(json.loads(line))
                except ValueError:
                    log.warning("Bad line from bridge: %r", line[:200])
        except (asyncio.TimeoutError, ConnectionError, ValueError) as exc:  # ValueError: line too long
            log.warning("Bridge %s dropped: %r", peer, exc)
        finally:
            if self.bridge_writer is writer:
                self.bridge_writer = None
                self.status.update(bridge=False, midi_in=None, midi_out=None)
                self.practice.stop()
                self.practice.reset_clock()
                self.metronome["running"] = False
                await self.broadcast(self.snapshot())
            writer.close()
            log.info("Bridge disconnected: %s", peer)

    async def _on_bridge_event(self, event):
        if not isinstance(event, dict):
            raise ValueError("bridge event must be a JSON object")
        kind = event.get("type")
        if isinstance(event.get("t"), (int, float)):
            self.practice.observe_clock(event["t"])
        if kind == "ping":
            return
        if kind == "status":
            self.status.update(midi_in=event.get("midi_in"), midi_out=event.get("midi_out"))
            await self.broadcast(self.snapshot())
            return
        if kind == "tick":
            self.practice.on_tick(event)
        if kind in ("note_on", "note_off", "sustain", "tick"):
            await self.broadcast(event)
        if kind == "note_on" and isinstance(event.get("t"), (int, float)):
            updates = self.practice.on_note(event)
            for update in updates:
                await self.broadcast(update)
            if updates and self.practice.active and not self.practice.timed and self.practice.exercise.finished:
                await self.broadcast(self.snapshot())  # a wait run ends on a key press, not on a timer

    async def _send_bridge(self, command):
        if not self.bridge_writer:
            return False
        try:
            self.bridge_writer.write((json.dumps(command) + "\n").encode())
            await self.bridge_writer.drain()
        except (ConnectionError, OSError) as exc:
            log.warning("Sending to bridge failed: %r", exc)
            self.bridge_writer.close()  # handle_bridge notices EOF and cleans up the status
            return False
        return True

    def _metronome_command(self):
        m = self.metronome
        return {"type": "metronome_start", "bpm": m["bpm"], "beats": m["beats"], "volume": m["volume"],
                "run": self.practice.run_id}

    # --- browser side ------------------------------------------------------

    async def on_browser_command(self, command):
        if not isinstance(command, dict):
            raise ValueError("command must be a JSON object")
        handler = {
            "metronome_start": self._cmd_metronome,
            "metronome_stop": self._cmd_metronome,
            "metronome_config": self._cmd_metronome,
            "select_song": self._cmd_select_song,
            "open_catalog": self._cmd_open_catalog,
            "set_selection": self._cmd_set_selection,
            "practice_start": self._cmd_practice_start,
            "practice_stop": self._cmd_practice_stop,
        }.get(command.get("type"))
        if handler is None:
            raise ValueError(f"unknown command: {command.get('type')!r}")
        await handler(command)
        await self.broadcast(self.snapshot())

    async def _cmd_select_song(self, command):
        song_id = command.get("id")
        if song_id is not None and not (self.store and self.store.get(song_id)):
            raise ValueError("unknown song")
        if song_id != self.song_id:
            await self._cmd_practice_stop({})
        self.song_id = song_id

    async def _cmd_open_catalog(self, command):
        """Copy a catalog entry into the library if needed, select it and set its tempo and metre."""
        entry = self.catalog.get(command.get("id"))
        if entry is None or not self.store:
            raise ValueError("unknown catalog entry")
        song = self.store.add_catalog(entry)
        await self._cmd_select_song({"id": song["id"]})
        if self.practice.active:  # reopening the song being practised keeps its run and tempo
            return
        bpm = round(entry.tempo * entry.beat_type / 4)  # the metronome counts the time signature's beat
        await self._cmd_metronome({"type": "metronome_config", "bpm": bpm, "beats": entry.beats,
                                   "volume": self.metronome["volume"]})

    async def _cmd_set_selection(self, command):
        if not self.song_id:
            raise ValueError("no song selected")
        await self._cmd_practice_stop({})
        try:
            self.store.set_selection(self.song_id, command.get("selection"))
        except (KeyError, TypeError, OverflowError) as exc:
            raise ValueError(f"invalid selection: {exc}") from exc

    async def songs_changed(self):
        """Called after an upload or delete through the HTTP API."""
        if self.song_id and not self.store.get(self.song_id):
            self.song_id = None
            await self._cmd_practice_stop({})
        await self.broadcast(self.snapshot())

    async def _cmd_practice_start(self, command):
        """Start (or restart) scoring the selection; the metronome restarts so tick 0 is the downbeat."""
        settings = validate_settings(command)
        if not self.bridge_writer:
            raise ValueError("the RPi bridge is not connected")
        song = self.store.get(self.song_id) if self.store and self.song_id else None
        if not song:
            raise ValueError("no song selected")
        was_timed = self.practice.timed
        beats = self.practice.start(song, self.store.score_path(song["id"]), settings, self.metronome)
        if settings["mode"] == "wait":
            if was_timed:  # the clicks belonged to the previous timed run
                self.metronome["running"] = False
                await self._send_bridge({"type": "metronome_stop"})
            return
        self.metronome.update(beats=min(max(beats, 1), 12), running=True)
        if not await self._send_bridge(self._metronome_command()):
            self.practice.stop()
            self.metronome["running"] = False
            raise ValueError("could not reach the RPi bridge")

    async def _cmd_practice_stop(self, _command):
        if not self.practice.active:
            return
        timed = self.practice.timed
        self.practice.stop()
        if timed:
            self.metronome["running"] = False
            await self._send_bridge({"type": "metronome_stop"})

    async def on_practice_finished(self):
        """A single (non-looping) run ended: stop the clicks and tell everyone."""
        self.metronome["running"] = False
        await self._send_bridge({"type": "metronome_stop"})
        await self.broadcast(self.snapshot())

    async def _cmd_metronome(self, command):
        """start/stop toggle playback; config only stores settings (and re-sends them if playing)."""
        command = validate_metronome(command)
        kind = command["type"]
        if kind == "metronome_stop":
            if self.practice.timed:
                self.practice.stop()
            self.metronome["running"] = False
            await self._send_bridge(command)
            return
        if self.practice.running and self.practice.timed:
            # The bar length comes from the song. A new tempo restarts the run from its count-in;
            # a volume change must not restart the clicks, or they would drift from the scoring.
            tempo_changed = command["bpm"] != self.metronome["bpm"]
            self.metronome.update(bpm=command["bpm"], volume=command["volume"])
            if tempo_changed:
                await self._cmd_practice_start(self.practice.settings)
            else:
                await self._send_bridge({"type": "metronome_volume", "volume": command["volume"]})
            return
        if self.practice.active and self.practice.timed:
            self.practice.stop()  # a finished timed run gives the metronome back
        self.metronome.update(bpm=command["bpm"], beats=command["beats"], volume=command["volume"])
        if kind == "metronome_start":
            self.metronome["running"] = True
        if self.metronome["running"] and not await self._send_bridge(self._metronome_command()):
            self.metronome["running"] = False  # nothing will play without a bridge
