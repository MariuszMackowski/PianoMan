"""Routes messages between the single RPi bridge and any number of browsers."""
import asyncio
import json
import logging
import math

from .activity import ActivityLog
from .exercise import HANDS
from .playback import build as build_playback
from .practice import Practice, validate_settings
from .score import parse_score

log = logging.getLogger("pianoman.hub")

BRIDGE_TIMEOUT_SECONDS = 15.0
PLAY_LEAD_SECONDS = 0.3  # sent with the notes: the bridge starts this long after receiving them
ALLOWED_BEATS = set(range(1, 13))
HANDS_FALLBACK_NOTICE = {"type": "notice", "message": "hands switched to both"}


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
        self.activity = ActivityLog(store.dir.parent / "activity.json") if store else None
        self.play_run = 0
        self.batch = None       # the latest zip import, shown to browsers that join later
        self.batch_task = None
        self.play_task = None  # follows a running "Posłuchaj" playback

    def snapshot(self):
        return {
            "type": "state",
            "status": self.status,
            "metronome": self.metronome,
            "songs": self.store.list() if self.store else [],
            "song": self.store.get(self.song_id) if self.store and self.song_id else None,
            "practice": self.practice.summary(),
            "playing": self.playing,
            "batch": self.batch,
        }

    @property
    def playing(self):
        return self.play_task is not None and not self.play_task.done()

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
        self._cancel_playback()  # the bridge silenced its player when its old session ended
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
                self._cancel_playback()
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
        if kind == "note_on" and self.activity:
            self._count_practice_time()

    def _count_practice_time(self):
        try:
            self.activity.note_played()
        except Exception:  # e.g. a full disk: losing minutes must not drop the keyboard
            log.exception("Recording practice time failed")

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
            "play_start": self._cmd_play_start,
            "play_stop": self._cmd_play_stop,
        }.get(command.get("type"))
        if handler is None:
            raise ValueError(f"unknown command: {command.get('type')!r}")
        reply = await handler(command)
        await self.broadcast(self.snapshot())
        return reply  # a note for the browser that sent the command, or None

    async def _cmd_select_song(self, command):
        song_id = command.get("id")
        if song_id is not None and not (self.store and self.store.get(song_id)):
            raise ValueError("unknown song")
        changed = song_id != self.song_id
        if changed:
            await self._cmd_practice_stop({})
            await self._cmd_play_stop({})
        self.song_id = song_id
        if changed and song_id is not None:
            await self._use_song_metre(self.store.get(song_id))

    async def _use_song_metre(self, song):
        """Set the metronome to the song's tempo and metre. A song without a written tempo
        (e.g. recognised from a PDF) keeps the current one."""
        tempo, beat_type = song.get("tempo"), song.get("beat_type") or 4
        bpm = round(tempo * beat_type / 4) if tempo else self.metronome["bpm"]  # the metronome counts the metre's beat
        beats = song.get("beats") if song.get("beats") in ALLOWED_BEATS else self.metronome["beats"]
        await self._cmd_metronome({"type": "metronome_config", "bpm": bpm, "beats": beats,
                                   "volume": self.metronome["volume"]})

    async def _cmd_open_catalog(self, command):
        """Copy a catalog entry into the library if needed, select it and set its tempo and metre."""
        entry = self.catalog.get(command.get("id"))
        if entry is None or not self.store:
            raise ValueError("unknown catalog entry")
        song = self.store.add_catalog(entry)
        reopened = song["id"] == self.song_id
        await self._cmd_select_song({"id": song["id"]})  # a newly chosen song sets the metronome itself
        if reopened and not self.practice.active:  # reopening the song being practised keeps its run and tempo
            await self._use_song_metre(song)

    async def _cmd_set_selection(self, command):
        if not self.song_id:
            raise ValueError("no song selected")
        await self._cmd_practice_stop({})
        await self._cmd_play_stop({})
        try:
            self.store.set_selection(self.song_id, command.get("selection"))
        except (KeyError, TypeError, OverflowError) as exc:
            raise ValueError(f"invalid selection: {exc}") from exc

    async def songs_changed(self):
        """Called after an upload or delete through the HTTP API."""
        if self.song_id and not self.store.get(self.song_id):
            self.song_id = None
            await self._cmd_practice_stop({})
            await self._cmd_play_stop({})
        await self.broadcast(self.snapshot())

    async def _cmd_practice_start(self, command):
        """Start (or restart) scoring the selection; the metronome restarts so tick 0 is the downbeat."""
        settings = validate_settings(command)
        if not self.bridge_writer:
            raise ValueError("the RPi bridge is not connected")
        song = self._current_song()
        await self._cmd_play_stop({})
        was_timed = self.practice.timed
        beats, hands_fallback = self.practice.start(song, self.store.score_path(song["id"]), settings, self.metronome)
        notice = HANDS_FALLBACK_NOTICE if hands_fallback else None
        if settings["mode"] == "wait":
            if was_timed:  # the clicks belonged to the previous timed run
                self.metronome["running"] = False
                await self._send_bridge({"type": "metronome_stop"})
            return notice
        self.metronome.update(beats=min(max(beats, 1), 12), running=True)
        if not await self._send_bridge(self._metronome_command()):
            self.practice.stop()
            self.metronome["running"] = False
            raise ValueError("could not reach the RPi bridge")
        return notice

    async def _cmd_practice_stop(self, _command):
        if not self.practice.active:
            return
        timed = self.practice.timed
        self.practice.stop()
        if timed:
            self.metronome["running"] = False
            await self._send_bridge({"type": "metronome_stop"})

    def _current_song(self):
        song = self.store.get(self.song_id) if self.store and self.song_id else None
        if not song:
            raise ValueError("no song selected")
        return song

    async def _cmd_play_start(self, command):
        """Play the selection (or the whole song) on the synth at the metronome's tempo."""
        hands = command.get("hands", "both")
        if hands not in HANDS:
            raise ValueError(f"hands must be one of {sorted(HANDS)}")
        if not self.bridge_writer:
            raise ValueError("the RPi bridge is not connected")
        song = self._current_song()
        score = parse_score(self.store.score_path(song["id"]).read_bytes())
        selection = song.get("selection") or {"start": 0, "end": len(score.measure_starts) - 1}
        quarter_seconds = 60.0 / self.metronome["bpm"] * score.beat_type / 4
        plan = build_playback(score, selection["start"], selection["end"], HANDS[hands], quarter_seconds)
        notice = None
        if not plan.notes and hands != "both":  # same as practice: play both hands instead of refusing
            plan = build_playback(score, selection["start"], selection["end"], None, quarter_seconds)
            notice = HANDS_FALLBACK_NOTICE
        if not plan.notes:
            raise ValueError("no notes in the selected measures")
        await self._cmd_practice_stop({})
        await self._cmd_play_stop({})
        if self.metronome["running"]:  # free-running clicks would not line up with the music
            self.metronome["running"] = False
            await self._send_bridge({"type": "metronome_stop"})
        self.play_run += 1
        command = {"type": "play", "notes": plan.notes, "run": self.play_run, "lead": PLAY_LEAD_SECONDS}
        if not await self._send_bridge(command):
            raise ValueError("could not reach the RPi bridge")
        self.play_task = asyncio.ensure_future(self._follow_playback(plan))
        return notice

    async def _follow_playback(self, plan):
        """Announce each measure as it starts so the browsers can scroll along, then the end."""
        loop = asyncio.get_running_loop()
        start = loop.time() + PLAY_LEAD_SECONDS
        try:
            for measure, at in plan.measure_times:
                if at >= plan.total:
                    break
                await asyncio.sleep(max(0.0, start + at - loop.time()))
                await self.broadcast({"type": "play_pos", "measure": measure})
            await asyncio.sleep(max(0.0, start + plan.total - loop.time()))
        finally:
            if self.play_task is asyncio.current_task():  # a cancelled run must not clear its successor
                self.play_task = None
        await self.broadcast(self.snapshot())

    def _cancel_playback(self):
        if self.play_task:
            self.play_task.cancel()
            self.play_task = None

    async def _cmd_play_stop(self, _command):
        if self.playing:
            self._cancel_playback()
            await self._send_bridge({"type": "play_stop"})

    async def on_practice_finished(self):
        """A single (non-looping) run ended: stop the clicks and tell everyone."""
        self.metronome["running"] = False
        await self._send_bridge({"type": "metronome_stop"})
        await self.broadcast(self.snapshot())

    async def _cmd_metronome(self, command):
        """start/stop toggle playback; config only stores settings (and re-sends them if playing)."""
        command = validate_metronome(command)
        kind = command["type"]
        if kind == "metronome_start":
            await self._cmd_play_stop({})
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
