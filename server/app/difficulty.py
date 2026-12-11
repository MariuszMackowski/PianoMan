"""Rough 1-5 difficulty of a score for a beginner, from what the notes demand.

Each factor adds to a base of 1; the weights were picked so that one-hand
five-finger drills land on 1, a two-hand minuet around 3 and the Moonlight
sonata opening at 4. It is a guide for sorting the catalog, not a grade.
"""
from collections import Counter

BLACK_KEYS = {1, 3, 6, 8, 10}


def _per_hand(notes):
    hands = {}
    for n in notes:
        hands.setdefault(n.staff, []).append(n)
    return hands


def factors(score, tempo):
    """Each named factor's contribution, so the UI or a test can explain a level."""
    notes = score.notes
    if not notes:
        return {}
    quarter_seconds = 60.0 / (tempo or 80)
    duration = max(sum(score.measure_lengths) * quarter_seconds, 1.0)
    onsets = len({n.onset for n in notes})
    speed = onsets / duration  # key presses (chords count once) per second

    hands = _per_hand(notes)
    span = max(max(n.midi for n in ns) - min(n.midi for n in ns) for ns in hands.values())
    chord_size = max(Counter((n.staff, n.onset) for n in notes).values())
    black = sum(1 for n in notes if n.midi % 12 in BLACK_KEYS) / len(notes)
    offsets = {round((n.offset * 12) % 12) for n in notes}  # position within the beat, in 12ths
    rhythm = 0.0
    if offsets - {0, 6}:
        rhythm = 0.8 if offsets & {4, 8} else 0.6  # triplets or 16ths
    elif 6 in offsets:
        rhythm = 0.3  # eighths

    return {
        "speed": min(1.2, max(0.0, (speed - 1.0) * 0.4)),
        "hands": 0.6 if len(hands) > 1 else 0.0,
        "chords": 0.0 if chord_size == 1 else 0.2 if chord_size == 2 else 0.4,
        "span": 0.0 if span <= 7 else 0.2 if span <= 12 else 0.4,
        "black_keys": 0.0 if black < 0.1 else 0.2 if black < 0.3 else 0.4,
        "rhythm": rhythm,
        "length": 0.3 if len(score.measure_starts) > 24 else 0.0,
    }


def level(score, tempo):
    if not score.notes:
        return 1
    return max(1, min(5, round(1 + sum(factors(score, tempo).values()))))
