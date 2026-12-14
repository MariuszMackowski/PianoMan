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

| Catalog | Catalog on the phone |
|---|---|
| ![Catalog](docs/screenshots/catalog-desktop.png) | ![Catalog on the phone](docs/screenshots/catalog-phone.png) |

## Features

- **Live scoring** of what you play against a MusicXML score (`.mxl`, `.musicxml`, `.xml`,
  e.g. exported from MuseScore).
- **PDF and photo import:** upload a PDF (scanned or exported from a notation program) or a
  picture of sheet music, and [Audiveris](https://github.com/Audiveris/audiveris) turns it into
  MusicXML. Recognition is not perfect, so listen to the result before practising it.
- **Posłuchaj (listen):** the Pi's synth plays the selected bars at the metronome tempo, with
  the current bar highlighted.
- **Two practice modes:**
  - *w tempie* (timed): a one-bar count-in from the metronome, then each key press is matched
    by pitch and timing. The rhythm tolerance is adjustable from 30 to 400 ms.
  - *czekaj na mnie* (wait for me): no tempo. The next notes light up in blue, on the staff and on
    the on-screen keyboard, and the score only moves on once you play them. Chords can be played
    in any order.
- **Practice a fragment:** tap the first and last measure to select a range. A run plays it once and scrolls back to its start; tick "w pętli" to repeat it.
  Each pass gets a score, and the history is saved to `data/history.jsonl`.
- **Right hand, left hand or both.**
- **Built-in catalog** with filters by category, level (1–5) and hand: generated drills
  (five-finger positions, scales, broken chords, chord progressions, rhythm) and short classical
  pieces and melodies. Each card shows your best score, and a "Co dalej" (what next) row suggests
  pieces just above the level you have mastered. Your own uploads appear under "Moje".
- **Metronome played by the Pi's own synth:** the clicks and your notes share one clock, so the
  timing scores are not affected by network delay. The tempo and time signature can be taken from
  the score.
- **Start screen and practice goals:** the app opens on a start screen with today's practice
  minutes, the week, a streak and a 28-day chart. Time counts while you play the keyboard (a
  pause over 2 minutes ends a session). Goals can be minutes a day, days a week (with a minimum
  per day) and minutes a week; the screen says how much is left. It also has "continue",
  favourites, suggestions, best results and the connection status.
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
- `omr/` is a small HTTP service around Audiveris, in its own container. The server sends it
  PDFs and pictures and gets MusicXML back.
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

This also builds the `omr` container for PDF import. The build downloads Audiveris (about
200 MB) and Tesseract language data from GitHub. Recognising a page takes 10–30 seconds.
Audiveris is packaged for x86_64 only: on an ARM machine the container runs under emulation
(slowly) or can be removed from `docker-compose.yml`, which only turns PDF import off.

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

## Catalog

Pieces live in `server/catalog/pieces/*.txt` in a compact text notation, which
`app/notation.py` turns into MusicXML when the server starts:

```
title: Menuet G-dur
composer: Ch. Petzold
category: Klasyka
time: 3/4
key: 1            # fifths: 1 = G major, -1 = F major
tempo: 100        # quarter notes per minute
RH: d5/4-5 g4/8 a4 b4 c5 | d5/4 g4 g4 | ...
LH: [g3 b3 d4]/2 a3/4 | b3/2. | ...
```

Notes are `c4`, `f#3` or `bb2`, a rest is `r`, and a chord is `[c3 e3 g3]`. A duration such as
`/4` or `/8.` applies until the next one. `-3` adds a fingering, `~` ties into the next note,
and `(3 a/8 b c)` is a triplet. Every measure must add up to the time signature, so rhythm typos
are caught on load. The drills are generated in `app/exercises.py`, and `app/difficulty.py`
estimates each level from tempo, hands, chords, hand span, black keys and rhythm.

## Tests

```bash
docker compose exec server python -m pytest -q
```

The tests cover MusicXML parsing (chords, voices, ties, pickup measures), timed and wait-mode
scoring, the hub's message routing, the catalog notation and listing, and the bridge's MIDI
parsing.

## Limitations

- Only the moment you press a key is scored, not how long you hold it.
- Repeats are played straight through as written, and only the first tempo marking is used.
- Using the keyboard's octave shift makes every note count as wrong.
- PDF import works best on clean printed or exported scores. Photos, handwriting, dense
  piano writing and text read by OCR (titles, tempo) often come out wrong, so the title is
  taken from the file name. A page with no music on it makes recognition take a second pass.
- The catalog pieces are short, simplified arrangements typed in by hand. Their rhythm is checked
  automatically, but a wrong pitch can slip through.
