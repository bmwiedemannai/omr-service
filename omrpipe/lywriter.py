"""Write the score as a LilyPond file the way one would type it by hand.

musicxml2ly turns MusicXML into LilyPond faithfully but machine-like. For songs and
choir pieces this writer gives the form of a hand-made file instead: one
`Name = \\relative c' { ... }` variable per voice with a bar per line, one
`\\lyricmode` block per verse, a header, and a score block that sets two voices on a
staff with stems up and down. A rest both voices of a staff share is written once
(`\\oneVoice r4 \\voiceOne`) with a spacer in the lower voice.

It writes notes, chords, rests, ties, fermatas, clef, key and time, repeats as bar
lines, lyrics and the title. It does not write slurs, dynamics, articulations, tuplets
or grace notes; `build()` returns None where the music needs what it cannot write
(a tuplet, more than two voices on a staff, a part of several staffs), and the service
then offers only the musicxml2ly file. What it leaves out is listed in the file's head.
"""
import re
from fractions import Fraction

STEPS = "CDEFGAB"
WORDS = ["One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine", "Ten"]
CHOIR = [("Sopran", "Alt"), ("Tenor", "Bass")]


def pitch_name(step, alter, german):
    low = step.lower()
    if german:
        if step == "B":
            return {0: "h", -1: "b", 1: "his", -2: "heses", 2: "hisis"}[alter]
        if alter < 0 and step in "EA":
            return low + "s" + "es" * (-alter - 1)
    return low + ("is" * alter if alter > 0 else "es" * -alter)


def durations(quarters):
    """A length in quarters as LilyPond durations to tie together: 1.5 -> ["4."],
    2.5 -> ["2", "8"]. None if it cannot be written with halves (a tuplet)."""
    out, left = [], Fraction(quarters)
    if left <= 0 or (left * 16).denominator != 1:
        return None
    while left > 0:
        for base in (16, 8, 4, 2, 1, Fraction(1, 2), Fraction(1, 4), Fraction(1, 8), Fraction(1, 16)):
            base = Fraction(base)
            number = str(int(4 / base)) if base <= 4 else {8: "\\breve", 16: "\\longa"}[int(base)]
            for dots, factor in ((2, Fraction(7, 4)), (1, Fraction(3, 2)), (0, Fraction(1))):
                if base * factor <= left and (dots == 0 or base * factor == left):
                    out.append(number + "." * dots)
                    left -= base * factor
                    break
            else:
                continue
            break
    return out


class Relative:
    """Octave marks of \\relative: each pitch is written relative to the one before."""

    def __init__(self, step="C", octave=4):
        self.step, self.octave = STEPS.index(step), octave

    def mark(self, step, octave):
        s = STEPS.index(step)
        near = self.octave + (-1 if s - self.step > 3 else 1 if s - self.step < -3 else 0)
        self.step, self.octave = s, octave
        return "'" * (octave - near) if octave >= near else "," * (near - octave)


def _events(part, div_start=1):
    """The part's bars as {voice: [(onset, dur, pitches or None, tie, fermata, lyrics)]}
    with attributes, all times in quarters. Returns (bars, problems)."""
    bars, div, problems = [], div_start, set()
    for meas in part.findall("measure"):
        bar = {"voices": {}, "attrs": {}, "barline": None, "opens": None, "length": Fraction(0)}
        t = last = Fraction(0)
        for el in meas:
            if el.tag == "attributes":
                if el.findtext("divisions"):
                    div = int(el.findtext("divisions"))
                if el.find("key") is not None:
                    bar["attrs"]["key"] = int(el.findtext("key/fifths") or 0)
                if el.find("time") is not None:
                    bar["attrs"]["time"] = (int(el.findtext("time/beats")), int(el.findtext("time/beat-type")))
                if el.find("clef") is not None:
                    c = el.find("clef")
                    bar["attrs"]["clef"] = (c.findtext("sign"), c.findtext("line"),
                                            int(c.findtext("clef-octave-change") or 0))
                if el.findtext("staves") and int(el.findtext("staves")) > 1:
                    problems.add("a part of several staffs")
            elif el.tag == "backup":
                t -= Fraction(int(el.findtext("duration")), div)
            elif el.tag == "forward":
                t += Fraction(int(el.findtext("duration")), div)
            elif el.tag == "barline" and el.get("location") == "left":
                rep = el.find("repeat")              # a repeat that starts with this bar
                if rep is not None and rep.get("direction") == "forward":
                    bar["opens"] = ".|:"
            elif el.tag == "barline":
                rep = el.find("repeat")
                style = el.findtext("bar-style")
                bar["barline"] = (":|." if rep is not None and rep.get("direction") == "backward" else
                                  ".|:" if rep is not None else
                                  "|." if style == "light-heavy" else "||" if style in ("light-light", "heavy-heavy")
                                  else bar["barline"])
            elif el.tag == "note":
                if el.find("grace") is not None:
                    problems.add("grace notes (left out)")
                    continue
                if el.find("time-modification") is not None:
                    problems.add("a tuplet")
                chord = el.find("chord") is not None
                dur = Fraction(int(el.findtext("duration") or 0), div)
                voice = el.findtext("voice") or "1"
                events = bar["voices"].setdefault(voice, [])
                pitch = el.find("pitch")
                p = None if pitch is None else (pitch.findtext("step"), int(float(pitch.findtext("alter") or 0)),
                                                int(pitch.findtext("octave")))
                tie = any(x.get("type") == "start" for x in el.findall("tie"))
                if chord and events and events[-1][2] is not None and p is not None:
                    events[-1][2].append(p)
                    events[-1][3] = events[-1][3] or tie
                else:
                    onset = t
                    events.append([onset, dur, None if p is None else [p], tie,
                                   el.find("notations/fermata") is not None,
                                   {int(ly.get("number", "1")): (ly.findtext("text") or "", ly.findtext("syllabic") or "single")
                                    for ly in el.findall("lyric")},
                                   el.find("rest") is not None and el.find("rest").get("measure") == "yes"])
                    last = dur
                    t += dur
                    bar["length"] = max(bar["length"], t)
        bars.append(bar)
    return bars, problems


def _voice_text(bars, voice, other, german, upper, lengths, starts=()):
    """One voice as LilyPond bars. `other`: the second voice of the staff (or None);
    a rest only one of the two has is the staff's rest: the upper voice writes it for
    both, the lower one a spacer. starts: the bars a piece starts with; one that is
    shorter than its metre is a pickup there too."""
    time = (bars[0]["attrs"].get("time") if bars else None) or (4, 4)
    rel = Relative()
    lines, ok = [], True
    carry = ""
    short_before = False                         # the bar before was written without its bar check
    for i, bar in enumerate(bars):
        mine = bar["voices"].get(voice, [])
        theirs = bar["voices"].get(other, []) if other else []
        tokens, t = [], Fraction(0)
        pieces = sorted(mine, key=lambda e: e[0])
        if other:
            # rests of the other voice that this voice has nothing against
            covered = lambda at: any(e[0] <= at < e[0] + e[1] for e in mine)
            pieces += [[e[0], e[1], "shared", False, False, {}, e[6]] for e in theirs
                       if e[2] is None and not covered(e[0])]
            pieces.sort(key=lambda e: e[0])
        length = lengths[i]

        def fill(upto):
            nonlocal t, ok
            if upto > t:
                d = durations(upto - t)
                if d is None:
                    ok = False
                    return
                tokens.extend("s" + x for x in d)
                t = upto
        for onset, dur, pitches, tie, fermata, _lyrics, whole in pieces:
            fill(onset)
            if onset < t:
                continue                          # overlapping events in one voice: drop the later
            d = durations(dur) if dur else None
            if d is None:
                ok = False
                continue
            if pitches is None or pitches == "shared":
                own_rest = pitches is None
                shared = other and (pitches == "shared" or not any(
                    e[0] <= onset < e[0] + e[1] for e in theirs))
                if shared and not upper:
                    tokens.extend("s" + x for x in d)
                elif shared:
                    tokens.append("\\oneVoice " + " ".join("r" + x for x in d) + " \\voiceOne")
                elif own_rest:
                    tokens.extend("r" + x for x in d)
            else:
                names = []
                for k, (step, alter, octave) in enumerate(sorted(pitches, key=lambda p: (p[2], STEPS.index(p[0])))):
                    names.append(pitch_name(step, alter, german) + rel.mark(step, octave))
                if len(names) > 1:
                    first = sorted(pitches, key=lambda p: (p[2], STEPS.index(p[0])))[0]
                    rel.step, rel.octave = STEPS.index(first[0]), first[2]
                    head = "<" + " ".join(names) + ">"
                else:
                    head = names[0]
                marks = "\\fermata" if fermata else ""
                parts = [head + d[0] + ("~" if len(d) > 1 or tie else "") + (marks if len(d) == 1 else "")]
                for k, x in enumerate(d[1:], 1):
                    last = k == len(d) - 1
                    parts.append((head if len(names) > 1 else re.sub(r"[',]+$", "", head)) + x
                                 + ("~" if not last or tie else "") + (marks if last else ""))
                tokens.extend(parts)
            t = onset + dur
        fill(length)
        attrs = ""
        if "key" in bar["attrs"] and i > 0:
            attrs += f"\\key {_key_name(bar['attrs']['key'], german)} \\major "
        if "time" in bar["attrs"] and i > 0:
            time = bar["attrs"]["time"]
            attrs += f"\\time {time[0]}/{time[1]} "
        if i > 0 and i in starts and 0 < length < Fraction(4 * time[0], time[1]):
            d = durations(length)
            whole = length / 4                   # an upbeat of several note values: \partial 8*5
            if d and len(d) == 1:
                attrs += f"\\partial {d[0]} "
            elif whole.denominator & (whole.denominator - 1) == 0:
                attrs += f"\\partial {whole.denominator}*{whole.numerator} "
        elif i > 0 and i in starts and short_before:
            # the piece before ended on a short bar without its bar check: this one counts anew
            attrs += "\\set Timing.measurePosition = #ZERO-MOMENT "
        if upper and bar["opens"]:
            # the repeat sign stands where the bar before ends; with a repeat ending there both
            before = bars[i - 1]["barline"] if i else None
            attrs += f'\\bar "{":..:" if before == ":|." else bar["opens"]}" '
        if upper and bar["barline"] and not (bar["barline"] == ":|." and i + 1 < len(bars) and bars[i + 1]["opens"]):
            tokens.append(f'\\bar "{bar["barline"]}"')
        # the last bar of a piece that is short by its upbeat: LilyPond would count it as a
        # bar that fails its check; the next piece sets the place in the bar anew (\partial)
        last = i + 1 in starts or i + 1 == len(bars)
        check = "" if last and 0 < length < Fraction(4 * time[0], time[1]) else " |"
        short_before = not check
        lines.append("  " + carry + attrs + " ".join(tokens) + check + (f"  % {i + 1}" if (i + 1) % 5 == 0 else ""))
    return "\n".join(lines), ok


def _key_name(fifths, german):
    step = "FCGDAEB"[(fifths + 1) % 7]
    alter = (fifths + 1) // 7
    return pitch_name(step, alter, german)


def _lyric_token(text):
    return text if re.fullmatch(r"[^\W\d_]+[,.;:!?']*", text) else '"' + text.replace('"', "'") + '"'


def build(root, title="", header=(), german=True, starts=()):
    """The score (an ElementTree root of the assembled MusicXML) as LilyPond text, or
    (None, why) if it needs what this writer cannot write. Returns (text, notes):
    notes = what was left out."""
    parts = root.findall("part")
    names = [p.findtext("part-name") or "" for p in root.iter("score-part")]
    staffs, problems = [], set()
    for part in parts:
        bars, why = _events(part)
        problems |= why
        staffs.append(bars)
    fatal = {p for p in problems if "left out" not in p}
    for bars in staffs:
        voices = sorted({v for b in bars for v in b["voices"]}, key=lambda v: (len(v), v))
        if len(voices) > 2:
            fatal.add("more than two voices on a staff")
    if fatal or not staffs:
        return None, sorted(fatal) or ["no parts"]
    nbars = max(len(b) for b in staffs)
    first = staffs[0][0]["attrs"] if staffs[0] else {}
    time = first.get("time", (4, 4))
    key = first.get("key", 0)
    out, left_out = [], sorted(problems)
    slurs = sum(1 for _ in root.iter("slur")) // 2
    dynamics = sum(1 for _ in root.iter("dynamics")) + sum(1 for _ in root.iter("wedge")) // 2
    if slurs:
        left_out.append(f"{slurs} slurs")
    if dynamics:
        left_out.append(f"{dynamics} dynamic marks")
    if sum(1 for _ in root.iter("articulations")):
        left_out.append("articulations")
    # the length of every bar: the longest any voice makes it (a pickup stays short)
    lengths = [max((bars[i]["length"] for bars in staffs if i < len(bars)), default=Fraction(0))
               for i in range(nbars)]
    full = Fraction(4 * time[0], time[1])
    variables, staff_blocks, lyric_voice = [], [], None
    choir = len(staffs) == 2 and all(len({v for b in bars for v in b["voices"]}) == 2 for bars in staffs)
    verses = {}
    for si, bars in enumerate(staffs):
        voices = sorted({v for b in bars for v in b["voices"]}, key=lambda v: (len(v), v))
        clef = bars[0]["attrs"].get("clef", ("G", "2", 0)) if bars else ("G", "2", 0)
        clef_name = {("G", "2"): "treble", ("F", "4"): "bass", ("C", "3"): "alto", ("C", "4"): "tenor",
                     ("C", "1"): "soprano"}.get(clef[:2], "treble") + {0: "", -1: "_8", 1: "^8"}.get(clef[2], "")
        block = []
        for vi, voice in enumerate(voices):
            name = CHOIR[si][vi] if choir else f"Part{WORDS[si % 10]}Voice{WORDS[vi]}"
            other = voices[1 - vi] if len(voices) == 2 else None
            text, ok = _voice_text(bars, voice, other, german, vi == 0, lengths, starts)
            if not ok:
                return None, ["a note value this writer cannot write"]
            partial = ""
            if lengths and 0 < lengths[0] < full:
                d = durations(lengths[0])
                partial = f"  \\partial {d[0]}\n" if d and len(d) == 1 else ""
            variables.append(f"{name} = \\relative c' {{\n{partial}{text}\n}}\n")
            block.append((name, vi))
            if lyric_voice is None:
                lyric_voice = name
        staff_blocks.append((clef_name, block, names[si] if si < len(names) else ""))
        if si == 0 and voices:
            for bar in bars:
                for onset, _d, pitches, _t, _f, lyr, _w in sorted(bar["voices"].get(voices[0], []), key=lambda e: e[0]):
                    for number, (text, kind) in sorted(lyr.items()):
                        verses.setdefault(number, []).append((text, kind))
    lyric_vars = []
    for number in sorted(verses):
        words = []
        for text, kind in verses[number]:
            words.append(_lyric_token(text))
            if kind in ("begin", "middle"):
                words.append("--")
        name = f"Verse{WORDS[(number - 1) % 10]}"
        body = " ".join(words)
        wrapped, line = [], ""
        for w in body.split(" "):
            if len(line) + len(w) > 76 and w != "--":
                wrapped.append(line.rstrip())
                line = ""
            line += w + " "
        wrapped.append(line.rstrip())
        lyric_vars.append((name, f'{name} = \\lyricmode {{\n  \\set stanza = "{number}."\n  '
                           + "\n  ".join(wrapped) + "\n}\n"))
    esc = lambda s: s.replace("\\", "").replace('"', "'")
    out.append("% Written by omr-service from a reading of the page. Not in this file"
               + (": " + ", ".join(left_out) + "." if left_out else ": nothing the reading had."))
    if german:
        out.append('\\include "deutsch.ly"')
    out.append('\\version "2.24.0"\n')
    out.append(f"global = {{ \\key {_key_name(key, german)} \\major \\time {time[0]}/{time[1]} }}\n")
    out.extend(variables)
    out.extend(text for _n, text in lyric_vars)
    head = [f'  title = "{esc(title)}"'] if title else []
    extra = [h for h in header if h != title]
    if extra:
        head.append(f'  subtitle = "{esc(extra[0])}"')
    if len(extra) > 1:
        head.append(f'  composer = "{esc(extra[-1])}"')
    out.append("\\header {\n" + "\n".join(head + ["  tagline = ##f"]) + "\n}\n")
    score = ["\\score {", "  \\new ChoirStaff <<" if len(staff_blocks) > 1 else "  <<"]
    for si, (clef_name, block, label) in enumerate(staff_blocks):
        score.append(f'    \\new Staff = "staff{WORDS[si % 10]}" <<')
        if label:
            score.append(f'      \\set Staff.instrumentName = "{esc(label)}"')
        score.append(f'      \\clef "{clef_name}"')
        for name, vi in block:
            way = ("\\voiceOne" if vi == 0 else "\\voiceTwo") if len(block) == 2 else "\\oneVoice"
            score.append(f'      \\new Voice = "{name}" {{ {way} \\autoBeamOff \\global \\{name} }}')
        score.append("    >>")
        if si == 0:
            for name, _text in lyric_vars:
                score.append(f'    \\new Lyrics \\lyricsto "{lyric_voice}" \\{name}')
    score += ["  >>", "  \\layout { indent = 0\\cm \\context { \\Score \\remove \"Bar_number_engraver\" } }",
              "  \\midi { \\tempo 4 = 100 }", "}"]
    out.append("\n".join(score))
    return "\n".join(out) + "\n", left_out
