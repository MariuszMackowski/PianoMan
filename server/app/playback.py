"""Turns the selected measures of a score into timed notes for the bridge to play ("Posłuchaj")."""
from dataclasses import dataclass

MAX_NOTES = 4000      # keeps the bridge command well under its line limit
VELOCITY = 80
LEGATO = 0.92         # a little air between repeated notes
MIN_SECONDS = 0.05
EPSILON = 1e-6


@dataclass
class Plan:
    notes: list          # [start_s, midi, duration_s, velocity], from the selection start
    measure_times: list  # [(measure index, start_s)]
    total: float         # seconds until the last note ends


def build(score, start_measure, end_measure, staff, quarter_seconds):
    """Plan playback of measures start..end (inclusive) for one staff or all (staff None).

    Tied notes become one long note; a unison written in both hands sounds once.
    """
    origin = score.measure_starts[start_measure]
    held = {}       # (midi, staff) -> [start_q, end_q, midi] of the note a tie may extend
    seen = {}       # (onset, midi) -> span: unisons across staves sound once
    spans = []
    for n in score.notes:
        if not start_measure <= n.measure <= end_measure or (staff is not None and n.staff != staff):
            continue
        key = (n.midi, n.staff)
        span = held.get(key)
        if n.tied and span and span[0] < n.onset <= span[1] + EPSILON:  # still sounding: extend it
            span[1] = max(span[1], n.onset + n.duration)
            continue
        twin = seen.get((n.onset, n.midi))
        if twin:  # keep the longer of the two copies; this staff's ties now extend the shared note
            twin[1] = max(twin[1], n.onset + n.duration)
            held[key] = twin
            continue
        span = [n.onset, n.onset + n.duration, n.midi]
        seen[(n.onset, n.midi)] = span
        held[key] = span
        spans.append(span)
        if len(spans) >= MAX_NOTES:
            break

    notes = [
        [round((start - origin) * quarter_seconds, 4), midi,
         round(max(MIN_SECONDS, (end - start) * quarter_seconds * LEGATO), 4), VELOCITY]
        for start, end, midi in spans
    ]
    measure_times = [
        (m, round((score.measure_starts[m] - origin) * quarter_seconds, 4))
        for m in range(start_measure, end_measure + 1)
    ]
    total = max((t + d for t, _, d, _ in notes), default=0.0)
    return Plan(notes, measure_times, total)
