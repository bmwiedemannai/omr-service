"""Read the notes of a simple hand-made LilyPond file, as truth for the bench.

Covers what the Singakademie song files use: one `NAME = \\relative PITCH { ... }`
variable per voice with plain notes, rests (`r`, `s`), durations with dots, ties (`~`),
and commands that do not change pitch or time (dynamics, slurs, `\\voiceOne`,
`\\override ...`, `\\bar "..."`). Note names follow `\\include "deutsch.ly"` when the
file has it (b = B flat, h = B), else LilyPond's default Dutch names (bes, b).

Not covered: chords `<c e>`, tuplets, `\\repeat`, `\\transpose`, nested `\\relative`,
variables used inside variables. `voices()` raises ValueError on input it cannot read
rather than guess.
"""
import re
from fractions import Fraction

STEPS = "cdefgab"
NATURAL = [0, 2, 4, 5, 7, 9, 11]


def _name_table(german):
    """note name -> (step index 0..6, alteration in semitones)"""
    table = {}
    for i, s in enumerate(STEPS):
        letter = "h" if (german and s == "b") else s
        table[letter] = (i, 0)
        for n in (1, 2):
            table[letter + "is" * n] = (i, n)
            table[letter + "es" * n] = (i, -n)
    table.update({"es": (2, -1), "eses": (2, -2), "as": (5, -1), "ases": (5, -2)})
    if german:
        table.update({"b": (6, -1), "heses": (6, -2)})
    return table


def _clean(body):
    body = re.sub(r"%[^\n]*", " ", body)                              # comments
    body = re.sub(r"\\override\s+\S+\s*=\s*(\"[^\"]*\"|#\S+)", " ", body)
    body = re.sub(r"\\(bar|tempo|set\s+\S+\s*=)\s*\"[^\"]*\"", " ", body)
    body = re.sub(r"\\(key\s+\S+\s+\\\w+|time\s+\d+/\d+|clef\s+\S+|partial\s+\S+)", " ", body)
    body = body.replace("|", " ")                                      # bar checks
    body = re.sub(r"\\[A-Za-z]+|\\[<>!()\[\]]", " ", body)            # other commands
    return re.sub(r"[()\[\]]", " ", body)


def _parse_relative(start, tokens, names):
    m = re.fullmatch(r"([a-h](?:is|es|s)*)([',]*)", start)
    if not m or m[1] not in names:
        raise ValueError(f"cannot read the \\relative pitch {start!r}")
    prev_step = names[m[1]][0]
    prev_oct = 3 + m[2].count("'") - m[2].count(",")       # c = C3, c' = C4
    dur = Fraction(1)
    t = Fraction(0)
    events = []
    for tok in tokens:
        tie = tok.endswith("~")
        tok = tok.rstrip("~")
        if not tok:
            if events and tie:
                events[-1] = events[-1][:3] + (True,)
            continue
        m = re.fullmatch(r"([a-h](?:is|es|s)*|r|s|R)([',]*)(\d*)(\.*)", tok)
        if not m or (m[1] not in "rsR" and m[1] not in names):
            raise ValueError(f"cannot read the LilyPond token {tok!r}")
        name, marks, number, dots = m.groups()
        if number:
            dur = Fraction(4, int(number))
            add = dur
            for _ in dots:
                add /= 2
                dur += add
        if name in "rsR":
            # a spacer rest "s" keeps the time but prints nothing
            events.append((t, None if name != "s" else "skip", dur, False))
        else:
            step, alter = names[name]
            octave = prev_oct
            if step - prev_step > 3:                       # nearest: at most a fourth away
                octave -= 1
            elif step - prev_step < -3:
                octave += 1
            octave += marks.count("'") - marks.count(",")
            prev_step, prev_oct = step, octave
            events.append((t, 12 * (octave + 1) + NATURAL[step] + alter, dur, tie))
        t += dur
    return events


def voices(path):
    """{variable name: [(time in quarters, midi | None | "skip", duration, tied)]}
    for every `NAME = \\relative X { ... }` in the file, plus the bar length:
    returns (voices, quarters per bar or None)."""
    with open(path, encoding="utf-8") as f:
        src = f.read()
    names = _name_table('\\include "deutsch.ly"' in src)
    out = {}
    for m in re.finditer(r"^(\w+)\s*=\s*\\relative\s+([a-h][a-z]*[',]*)\s*\{", src, re.M):
        depth, i = 1, m.end()
        while depth and i < len(src):
            depth += {"{": 1, "}": -1}.get(src[i], 0)
            i += 1
        out[m[1]] = _parse_relative(m[2], _clean(src[m.end():i - 1]).split(), names)
    tm = re.search(r"\\time\s+(\d+)/(\d+)", src)
    bar = Fraction(4 * int(tm[1]), int(tm[2])) if tm else None
    return out, bar


def key_fifths(path):
    """The first `\\key X \\major|\\minor` of the file as a number of sharps (+) / flats (-)."""
    with open(path, encoding="utf-8") as f:
        src = f.read()
    m = re.search(r"\\key\s+([a-h][a-z]*)\s+\\(major|minor)", src)
    if not m:
        return None
    step, alter = _name_table('\\include "deutsch.ly"' in src)[m[1]]
    fifths = {0: 0, 1: 2, 2: 4, 3: -1, 4: 1, 5: 3, 6: 5}[step] + 7 * alter
    return fifths - 3 if m[2] == "minor" else fifths
