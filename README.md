# PianoMan

A home piano practice coach. While you play a MIDI keyboard, PianoMan follows the sheet
music and colours every note: green if you hit it, orange if you were early or late,
red if the note was wrong or missed. It runs on your own network. A Raspberry Pi reads the
keyboard, and a small server shows the score in any browser (laptop or phone).

The UI is in Polish.

| Desktop: timed mode | Phone: "wait for me" mode |
|---|---|
| ![Desktop, timed practice](docs/screenshots/desktop-timed.png) | ![Phone, wait mode](docs/screenshots/phone-wait.png) |

| Phone, practice settings | Phone held sideways |
|---|---|
| ![Phone settings sheet](docs/screenshots/phone-settings.png) | ![Phone landscape](docs/screenshots/phone-landscape.png) |

## Features

- **Live scoring** of what you play against a MusicXML score (`.mxl`, `.musicxml`, `.xml`,
  e.g. exported from MuseScore).
- **Two practice modes:**
  - *w tempie* (timed): a one-bar count-in from the metronome, then each key press is matched
    by pitch and timing. The rhythm tolerance is adjustable from 30 to 400 ms.
  - *czekaj na mnie* (wait for me): no tempo. The next notes light up in blue, on the staff and on
    the on-screen keyboard, and the score only moves on once you play them. Chords can be played
    in any order.
- **Practice a fragment:** tap the first and last measure to select a range, then loop it.
  Each pass gets a score, and the history is saved to `data/history.jsonl`.
- **Right hand, left hand or both.**
- **Metronome played by the Pi's own synth:** the clicks and your notes share one clock, so the
  timing scores are not affected by network delay. The tempo and time signature can be taken from
  the score.
- **Synced across devices:** the laptop and phone show the same song, selection and metronome.
- **Phone layout:** control tiles at the top, the score on one line that scrolls to the bar you
  are playing, and a compact keyboard at the bottom. Everything fits on one screen.

## How it works

```
MIDI keyboard ──USB──> Raspberry Pi ─┬─> FluidSynth (makes the piano sound, unchanged)
                                     └─> bridge.py ──TCP (JSON lines)──> server (Docker)
                                            ▲                              │  FastAPI + WebSocket
                                            └──── metronome commands ──────┤  scoring, songs, history
                                                                           ▼
                                                               browser (laptop / phone)
                                                               OpenSheetMusicDisplay
```

- `bridge/bridge.py` runs on the Pi as a systemd service. It listens to the keyboard next to the
  existing synth (ALSA allows several readers), sends note events with timestamps from the Pi's
  clock, and plays the metronome on the synth.
- `server/` is a FastAPI app. It parses the MusicXML, scores the notes you play
  (`app/exercise.py`, `app/wait_exercise.py`) and pushes the results to browsers over WebSocket.
- `server/static/` is a plain HTML and JavaScript frontend. The score is drawn by
  [OpenSheetMusicDisplay](https://opensheetmusicdisplay.org/), which is vendored under its BSD-3
  licence.

## Setup

What you need: a MIDI keyboard on a Raspberry Pi that already makes sound through FluidSynth, and
a machine with Docker on the same network. All devices in this setup are on Tailscale, but any
LAN works.

### 1. Server

```bash
docker compose up -d --build
```

The UI is served on port `8090` (`WEB_PORT`). The Pi bridge connects on port `8765`
(`BRIDGE_PORT`). Uploaded songs and the practice history go to `./data`.

Both ports are open to the whole network with no authentication, so run the server only on a
network you trust.

### 2. Bridge on the Raspberry Pi

```bash
SERVER=<server IP or hostname>
mkdir -p ~/pianoman && cd ~/pianoman
curl -fsSO http://$SERVER:8090/bridge/bridge.py
curl -fsSO http://$SERVER:8090/bridge/pianoman-bridge.service
sed -i "s/SERVER_HOST/$SERVER/" pianoman-bridge.service
pip3 install --user python-rtmidi
sudo cp pianoman-bridge.service /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now pianoman-bridge
```

By default the bridge opens the first MIDI input whose name contains `Keystation` and the first
output whose name contains `FLUID Synth`. Change this with `--midi-in` and `--midi-out`.

### 3. A drum sound for the metronome

Clicks are sent on MIDI channel 10 (GM drums: notes 76 and 77, wood blocks). The synth needs a
drum kit loaded on that channel. With the SquishBox / fluidpatcher setup, for example, add a
channel 10 entry to the patch in your bank file:

```yaml
patches:
  Piano:
    1: YourPiano.sf2:000:000
    10: TimGM6mb.sf2:128:000
```

## Tests

```bash
docker compose exec server python -m pytest -q
```

The tests cover MusicXML parsing (chords, voices, ties, pickup measures), timed and wait-mode
scoring, the hub's message routing, and the bridge's MIDI parsing.

## Limitations

- Only the moment you press a key is scored, not how long you hold it.
- Repeats are played straight through as written, and only the first tempo marking is used.
- Using the keyboard's octave shift makes every note count as wrong.
