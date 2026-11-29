"""Compare the carrier reading with a second reader's, bar by bar.

Both readers saw the same page, so their readings are laid side by side by the page's
own structure: system by system in order, staff by staff, bar by bar. Where the two
disagree about that structure (another number of systems, of staffs in a system, of
bars in a staff) the stretch is not compared, and that is said; nothing is guessed
across a mismatch except inside one staff, where bars are aligned by their content.

A bar is the set of (onset, pitch, duration) of its sounding notes, whatever voices an
engine put them in. The second reader only confirms or questions a bar. Its word
counts for a part only if it agrees with the carrier in at least GATE of that part's
bars (an engine that is mostly elsewhere says nothing about one bar); a part where it
does not is reported.
"""
from collections import Counter
from fractions import Fraction

from . import compare, musicxml

GATE = 0.8


def second_systems(paths):
    """The systems of a second reading (its files in order, e.g. the movements
    Audiveris splits a page into): [[bars of staff 0, bars of staff 1, ...], ...],
    a bar being a sorted tuple of (onset, midi, duration)."""
    systems = []
    for path in paths:
        score = musicxml.read(path)
        if not score.bars:
            continue
        slots = [(p, s + 1) for p, n in enumerate(score.staves) for s in range(n)]
        bars = {slot: [[] for _ in range(score.bars[slot[0]])] for slot in slots}
        for n in musicxml.sounding(score.notes):
            bars[(n.part, n.staff)][n.bar].append((n.onset, n.midi, n.dur))
        starts = sorted(set(score.systems[0]) | {0})
        total = max(score.bars)
        for a, b in zip(starts, starts[1:] + [total]):
            systems.append([[tuple(sorted(bar)) for bar in bars[slot][a:b]] for slot in slots])
    return systems


def fmt(key):
    return " ".join(musicxml.fmt(*note) for note in key)


def compare_page(carrier, second):
    """carrier: [(system id, [(part, staffs of the part, [(bar number, key per staff
    of the part)])])] for the systems of one page, top to bottom; second: the output
    of second_systems for the same page.
    Returns ({(part, bar number): (agrees, the second reading as text)}, [notes],
    {system id: (staffs the second reader has, staffs the carrier has)} for the systems
    whose number of staffs the two do not agree on)."""
    out, notes, disputed = {}, [], {}
    if len(carrier) != len(second):
        notes.append(f"{len(second)} systems where the first reader has {len(carrier)}; "
                     "the page is not compared")
        return out, notes, disputed
    for k, ((system, parts), staffs) in enumerate(zip(carrier, second)):
        if sum(n for _p, n, _b in parts) != len(staffs):
            notes.append(f"system {k + 1}: {len(staffs)} staffs where the first reader has "
                         f"{sum(n for _p, n, _b in parts)}; not compared")
            disputed[system] = (len(staffs), sum(n for _p, n, _b in parts))
            continue
        slot = 0
        for part, nstaves, bars in parts:
            theirs = [tuple(sorted(note for s in range(nstaves) for note in staffs[slot + s][i]))
                      for i in range(max((len(staffs[slot + s]) for s in range(nstaves)), default=0))]
            slot += nstaves
            mine = [(number, tuple(sorted(note for key in keys for note in key))) for number, keys in bars]
            if len(mine) == len(theirs):
                pairs = {i: i for i in range(len(mine))}
            else:
                # one staff with another number of bars: align by content
                pairs = compare.align_bars([Counter((o, p) for o, p, _d in key) for _n, key in mine],
                                           [Counter((o, p) for o, p, _d in key) for key in theirs])
                pairs = {mi: ti for ti, mi in pairs.items()}
                notes.append(f"system {k + 1}, part {part}: {len(theirs)} bars where the first reader "
                             f"has {len(mine)}; aligned by their notes")
            for mi, (number, key) in enumerate(mine):
                if mi in pairs:
                    other = theirs[pairs[mi]]
                    out[(part, number)] = (key == other, fmt(other))
    return out, notes, disputed


def gate(results, parts):
    """results: {(part, bar): (agrees, text)}. Returns ({part: share of agreeing bars},
    set of parts whose second reading is not used)."""
    share, out = {}, set()
    for part in parts:
        mine = [a for (p, _b), (a, _t) in results.items() if p == part]
        if not mine:
            continue
        share[part] = Fraction(sum(mine), len(mine))
        if share[part] < Fraction(GATE).limit_denominator(100):
            out.add(part)
    return share, out
