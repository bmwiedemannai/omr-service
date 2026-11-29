"""Split a staff that carries two voices (a choir staff in close score) into two lines.

Engines write such a staff as two voices by stem direction. Where both voices sing the
same note the print has one notehead with two stems, or one shared rest, and the
engine gives it to one voice only; here it goes to both. Where an engine wrote one
voice with chords, the top notes form the upper line and the bottom notes the lower.
"""
from collections import defaultdict
from typing import NamedTuple


class Event(NamedTuple):
    bar: int
    onset: object            # Fraction
    midi: int | None         # None = rest
    dur: object              # Fraction
    shared: bool = False     # taken over from the other voice (one notehead, two stems)


def _voice_key(v):
    return (0, int(v)) if str(v).isdigit() else (1, str(v))


def _events(notes):
    """[(onset, [midi, ...] or None, dur)] of one voice in one bar, chords merged."""
    out = []
    for n in notes:
        if n.grace or n.tie_stop:
            continue
        if n.chord and out and out[-1][1] is not None and n.midi is not None:
            out[-1][1].append(n.midi)
        else:
            out.append((n.onset, None if n.midi is None else [n.midi], n.dur))
    return out


def _covered(events, onset):
    return any(o <= onset < o + d for o, _p, d in events)


def two_lines(notes):
    """notes: the Notes of ONE staff (musicxml.Note). Returns (upper, lower, extra):
    two lists of Event sorted by (bar, onset), and the number of notes in a third or
    further voice, which are left out (and must be reported by the caller)."""
    by_bar = defaultdict(lambda: defaultdict(list))
    for n in notes:
        by_bar[n.bar][n.voice].append(n)
    upper, lower, extra = [], [], 0
    for bar in sorted(by_bar):
        vs = sorted(by_bar[bar], key=_voice_key)
        ev = [_events(by_bar[bar][v]) for v in vs]
        extra += sum(len(p or []) for e in ev[2:] for _o, p, _d in e)
        if len(ev) == 1:
            ev.append([])
        a, b = ev[0], ev[1]
        up = [Event(bar, o, None if p is None else max(p), d) for o, p, d in a]
        lo = [Event(bar, o, None if p is None else min(p), d) for o, p, d in b]
        # what one voice has alone belongs to both: a shared notehead or rest,
        # or the far note of a chord the engine put on one stem
        up += [Event(bar, o, None if p is None else max(p), d, True)
               for o, p, d in b if not _covered(a, o)]
        lo += [Event(bar, o, None if p is None else min(p), d, True)
               for o, p, d in a if not _covered(b, o)]
        upper += sorted(up, key=lambda e: e.onset)
        lower += sorted(lo, key=lambda e: e.onset)
    return upper, lower, extra
