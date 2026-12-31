"""support: which readers have the notes of a bar, why the vote left it open, and what they
read instead.

out/reader.json of the vote (partitur's e11c_jobread.py --vote, the farm's e11-reader) has
the word of four readers per bar: the map reader M ("m9" in the file, whatever its version),
v4, the head reader and the graph reader. risk.load_reader keeps one word of it for the risk
model; this module gives review the rest. It changes no risk and no note: a suggestion is a
line for the option "fixes" that a person takes or leaves.

A bar gets a suggestion where at least SUGGEST_MIN readers, the graph reader among them,
have the same notes, no reader has the notes of the reading, and the bar fills the metre.
Not where every note of the bar is moved by the same number of staff steps (shift(): one side
has the clef, its octave or a staff line wrong, a matter of the whole staff), and not for a
part with several staffs (a line of "fixes" replaces the whole bar). All four read the same
detector maps and are wrong together: on phone photos (Taize, 23 Dec 2026) most suggestions
without the shift rule replaced a right bar by one read in a wrong clef, while on the BWV 248
prints the readers had the clef right. So a shift is a reason to look (reader.shift), no more.
Nor where the readers only leave out notes the reading has.

The other suggestion is the reading's own bar with a second dot (inkmap-omr reader_job --repair
ddot, the bar's "repair"): a dotted value and a short note leave a gap, a reader sees two dots
there, and with the gap filled the bar has the length of the others and the vote's readers. A
lost rest leaves the same gap, and a print may lack the dot itself: the page has to be looked at.
"""
import json
import os
import re
from collections import Counter
from fractions import Fraction

from . import musicxml

READERS = ("m9", "v4", "head", "graph")
NAMES = {"m9": "map reader", "v4": "map reader v4", "head": "head reader", "graph": "graph reader"}
SUGGEST_MIN = 3
SUGGEST_WITH = "graph"
STEPS = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}


def events(reading):
    """'0:65/1.5 1.5:67/0.5~' -> [(onset, midi, duration, tied)], sorted; [] for "R" (rests)."""
    out = []
    for token in (reading or "").split():
        if token == "R":
            continue
        onset, _, rest = token.partition(":")
        midi, _, dur = rest.partition("/")
        out.append((_quarters(onset), int(midi), _quarters(dur.rstrip("~")), dur.endswith("~")))
    return sorted(out)


def _quarters(text):
    # the file has six digits: 0.333333 is a third
    return Fraction(text).limit_denominator(192)


def load(out_dir):
    """{(part, bar): [entry per staff]}, 1-based like bars.json; {} where the reader did not
    run or read without a vote (an older farm, the reread after an adaptation)."""
    try:
        with open(os.path.join(out_dir, "reader.json"), encoding="utf-8") as f:
            bars = json.load(f).get("bars", {})
    except FileNotFoundError:
        return {}
    out = {}
    for key, value in sorted(bars.items()):
        m = re.fullmatch(r"P(\d+)/s(\d+)/b(\d+)", key)
        if m and value.get("readers"):
            out.setdefault((int(m[1]), int(m[3])), []).append(dict(value, staff=int(m[2])))
    return out


def starts(out_dir):
    """{(part, bar): "none" | "doubt"} for the bars of a line without a trusted clef (the
    "start" omrpipe carry gives a bar in out/manifest.json), 1-based like bars.json. It
    holds whether or not a reader ran."""
    try:
        with open(os.path.join(out_dir, "manifest.json"), encoding="utf-8") as f:
            man = json.load(f)
    except (OSError, ValueError):
        return {}
    out = {}
    for page in man.get("pages", []) + man.get("empty", []):
        for bar in page.get("bars", []):
            m = re.fullmatch(r"P(\d+)/s(\d+)/b(\d+)", bar.get("id", ""))
            state = (bar.get("start") or {}).get("state")
            if m and state in ("none", "doubt"):
                key = (int(m[1]), int(m[3]))
                out[key] = "none" if "none" in (state, out.get(key)) else "doubt"
    return out


def start_reason(state):
    """The reason of a bar on a line without a clef to trust ("none") or with one in doubt."""
    if state == "none":
        return {"code": "reader.no_clef", "detail": "this line prints no clef, and none could "
                "be carried over from the lines before it: every reader stands on a guessed "
                "clef and key here"}
    return {"code": "reader.clef_doubt", "detail": "the notes of this line were not read "
            "in the clef that the line prints, or a second clef was seen: every reader "
            "stands on a doubtful clef here"}


def onsets(out_dir):
    """True where the reader job compared the reading with its own onsets (out/reader.json
    "onsets": "manifest": a manifest of 23 Dec 2026 or later and a reader job that takes them).
    Its "agrees" and every reader's "homr" then need no correct()."""
    try:
        with open(os.path.join(out_dir, "reader.json"), encoding="utf-8") as f:
            return json.load(f).get("onsets") == "manifest"
    except (FileNotFoundError, ValueError):
        return False


def correct(entry, notes):
    """The entry with every reader that has exactly the notes of the reading counted as
    agreeing. For a reader job that had no onsets (onsets() false: a manifest written before
    23 Dec 2026, or an older reader job): it rebuilt the reading from the notes' order, so a
    second voice that enters in the middle of the bar landed on its first beat there, and
    readers that agree were said to differ (Taize photos: 123 of 1,229 bars). Only a "no" is
    corrected. notes: the staff's sounding notes in the score [(onset, midi, duration)]."""
    mine = {(Fraction(on), midi, Fraction(dur)) for on, midi, dur in notes}
    readers, better = {}, False
    for name, op in entry["readers"].items():
        if op and op.get("homr") is False and mine and {e[:3] for e in events(op.get("reading"))} == mine:
            op, better = dict(op, homr=True), True
        readers[name] = op
    if not better:
        return entry
    out = dict(entry, readers=readers)
    # open only for want of readers that agree: the vote's rule asks for two
    if str(entry.get("why") or "").startswith("need_") and len(opinions(out)[0]) >= 2:
        out["agrees"] = True
        del out["why"]
    return out


def upbeat(entry):
    """The entry of a bar that is an upbeat (risk.pickups): the vote left it open only because
    it does not fill the metre ("fill_bad": the readers have the notes of the reading). An
    upbeat need not, so the readers' agreement stands."""
    if entry.get("why") != "fill_bad":
        return entry
    out = dict(entry, agrees=True, upbeat=True)
    del out["why"]
    return out


# why a reader has no word on a bar (its "open" in out/reader.json)
SILENT = {"unplaced": "its bars of this staff could not be laid on the bars of the reading",
          "low_conf": "it was not sure of its own reading",
          "voices_col": "it could not tell the two voices apart",
          "voices_dir": "it could not tell the two voices apart",
          "voices_fill": "it could not tell the two voices apart",
          "voices_stem": "it could not tell the two voices apart",
          "fill": "its own reading does not fill the bar",
          "stemless": "it saw a filled notehead without a stem",
          "hollow_beamed": "it saw a hollow notehead under a beam",
          "pos_clash": "it saw two noteheads in one place",
          "clef_change": "it does not read a clef inside a line",
          "key_change": "it does not read a key signature inside a line"}
# the vote's word for a bar on a line without a trusted clef (inkmap-omr reader_job, from the
# "start" omrpipe carry puts on such bars): the readers all stand on the same clef and key there
NO_START = "no clef/key at system start"
DOUBT_START = "clef at system start in doubt"


def silent(entry):
    """{reader: why it has no word on the bar}, for the readers opinions() counts as silent."""
    out = {}
    for name in READERS:
        op = entry["readers"].get(name)
        if not op or op.get("reading") is None:
            out[name] = "it found no bar here"
        elif op.get("open"):
            out[name] = SILENT.get(str(op["open"]), str(op["open"]))
        elif op.get("homr") is None:
            out[name] = "its bar was not compared"
    return out


def _silent_text(entry, none):
    why = silent(entry)
    return "no word from " + "; ".join(f"{NAMES[n]} ({why[n]})" if n in why else NAMES[n] for n in none)


def opinions(entry):
    """(readers with the notes of the reading, {other notes: readers}, readers without a word)."""
    back, other, none = [], {}, []
    for name in READERS:
        op = entry["readers"].get(name)
        if not op or op.get("reading") is None or op.get("open") or op.get("homr") is None:
            none.append(name)
        elif op["homr"]:
            back.append(name)
        else:
            other.setdefault(op["reading"], []).append(name)
    return back, other, none


def alternative(entry, homr=None):
    """(notes, readers) the readers agree on against the reading, by the rule at the top; or
    None. homr: the reading's own notes [(onset, midi, duration)], for the octave."""
    back, other, _none = opinions(entry)
    if back or not other or (entry.get("checks") or {}).get("fill") is not True:
        return None
    notes, who = min(other.items(), key=lambda x: (-len(x[1]), x[0]))
    if len(who) < SUGGEST_MIN or SUGGEST_WITH not in who or notes == "R":
        return None
    if homr is not None and (shift(events(notes), homr) or _only_leaves_out(events(notes), homr)):
        return None
    return notes, who


def _only_leaves_out(evs, homr):
    """Nothing but notes missing against the reading: the readers miss a second voice more
    often than the reading invents a note."""
    return {e[:3] for e in evs} < {(Fraction(on), midi, Fraction(dur)) for on, midi, dur in homr}


def place(midi):
    """The two staff steps a pitch can stand on (F sharp / G flat), C0 = 0."""
    octave, pc = divmod(midi, 12)
    return {7 * (octave - 1 + k // 12) + n for n, step in enumerate(STEPS.values())
            for k in (-12, 0, 12) if abs(step + k - pc) <= 1}


def shift(evs, homr):
    """The number of staff steps every note of the readers' bar is moved against the reading's
    (0: the same places, another key), or None: the bars differ in more than that."""
    a = sorted({(on, midi, dur) for on, midi, dur, _tie in evs})
    b = sorted({(Fraction(on), midi, Fraction(dur)) for on, midi, dur in homr})
    if not a or [(on, dur) for on, _m, dur in a] != [(on, dur) for on, _m, dur in b]:
        return None
    steps = None
    for (_o, x, _d), (_p, y, _e) in zip(a, b):
        mine = {p - q for p in place(x) for q in place(y)}
        steps = mine if steps is None else steps & mine
    return min(steps, key=lambda s: (abs(s), s)) if steps else None


spell = musicxml.spell      # the name of a pitch by the key, 'G#4' in A major


def _length(q):
    return str(q.numerator) if q.denominator == 1 else f"{q.numerator}/{q.denominator}"


def line(evs, fifths=0, known=(), two_voices=False, length=None):
    """The notes as a line of omrpipe/fix.py, and whether the voices in it are a guess.
    Notes that start together and are equally long are a chord; with two voices on the staff
    the top note is the upper voice instead. A note goes to the first voice that is free.
    Where nothing sounds, the first voice has a rest; length (quarters) fills the end."""
    voices, guess = [], False
    for onset in sorted({e[0] for e in evs}):
        stacks = []
        mine = sorted((e for e in evs if e[0] == onset), key=lambda e: -e[1])
        for _on, midi, dur, tied in mine:
            same = next((s for k, s in enumerate(stacks)
                         if s[0] == dur and not (two_voices and k == 0)), None)
            if same:
                same[1].insert(0, midi)
                same[2] = same[2] or tied
            else:
                stacks.append([dur, [midi], tied])
        if two_voices and len(mine) != 2:
            guess = True                        # one notehead for both voices, or a chord in one
        free = [v for v in voices if v["end"] <= onset]
        for dur, midis, tied in stacks:
            if free:
                voice = free.pop(0)
            else:
                voice = {"end": Fraction(0), "out": []}
                voices.append(voice)
            _gap(voice, onset, evs, voice is voices[0])
            voice["out"].append("+".join(spell(m, fifths, known) for m in midis)
                                + "/" + _length(dur) + ("~" if tied else ""))
            voice["end"] = onset + dur
    end = max([length or Fraction(0)] + [v["end"] for v in voices])
    for voice in voices:
        _gap(voice, end, evs, voice is voices[0])
    return " | ".join(" ".join(v["out"]) for v in voices), guess or (len(voices) > 1 and not two_voices)


def _gap(voice, until, evs, first):
    """Fill a voice up to `until`: rests (first voice) where nothing sounds, else gaps."""
    t = voice["end"]
    if t >= until:
        return
    cuts = sorted({t, until} | {x for on, _m, dur, _t in evs for x in (on, on + dur) if t < x < until})
    runs = []
    for a, b in zip(cuts, cuts[1:]):
        silent = first and not any(on < b and on + dur > a for on, _m, dur, _t in evs)
        if runs and runs[-1][0] == silent:
            runs[-1][1] += b - a
        else:
            runs.append([silent, b - a])
    voice["out"] += [("r/" if silent else "s/") + _length(d) for silent, d in runs]
    voice["end"] = until


def _double_dot(entry, notes, names, two_voices, tied):
    """The reading's bar with the missing second dots of the entry's "repair", or None: the bar
    is confirmed, nothing was offered, or the score has no such dotted value there (any more).
    {"kind": "ddot", "conf"} beside suggestion()'s; "readers": those that see two dots."""
    rep = entry.get("repair") or {}
    if entry.get("agrees") or rep.get("kind") != "ddot" or rep.get("refused") or not rep.get("holes"):
        return None
    evs = sorted({(Fraction(on), midi, Fraction(dur), (on, midi) in tied) for on, midi, dur in notes})
    moved = Fraction(0)
    for on, dur in sorted((Fraction(on), Fraction(dur)) for on, dur in rep["holes"]):
        on += moved                                 # the holes stand at the onsets as read
        evs = [(o + dur / 6 if o >= on + dur else o, midi, d + dur / 6 if (o, d) == (on, dur) else d, t)
               for o, midi, d, t in evs]
        moved += dur / 6
    # with the holes filled the bar has to be the one the readers were asked about (the score may
    # have been corrected since)
    if {(o, d) for o, _m, d, _t in evs} - {(Fraction(o), Fraction(d)) for o, d in rep["notes"]}:
        return None
    text, guess = line(evs, 0, names, two_voices, max(Fraction(o) + Fraction(d) for o, d in rep["notes"]))
    seen = [NAMES[r] for r in READERS if rep["readers"].get(r)]
    return {"kind": "ddot", "fix": text, "readers": seen, "conf": rep.get("conf"), "voices_guessed": guess}


def suggestion(entries, notes, names, two_voices=False, length=None, tied=()):
    """What the readers have instead of the reading's bar, for review.json: {"fix", "read",
    "readers", "voices_guessed"}, or the reading with a second dot (_double_dot), or None.
    entries: load()'s of the bar; notes: the sounding notes of the reading [(onset, midi, dur)];
    names: {midi: name} as the reading spells them; tied: its (onset, midi) tied to the next."""
    if len(entries) != 1 or entries[0]["staff"] != 1:
        return None
    entry = entries[0]
    found = alternative(entry, notes)
    if not found:
        return _double_dot(entry, notes, names, two_voices, tied)
    reading, who = found
    graph = entry["readers"][SUGGEST_WITH]            # its ties are the print's, M's and v4's are not
    evs = events(graph.get("reading_t") or reading)
    fifths = _fifths(graph)
    text, guess = line(evs, fifths, names, two_voices, length)
    return {"fix": text, "read": reading, "readers": [NAMES[r] for r in who], "voices_guessed": guess}


def _list(names):
    names = [NAMES[n] for n in names]
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def _fifths(entry):
    """The key the readers read the staff in (the entry's "ctx": 'treble/3'), 0 if unknown."""
    ctx = str(entry.get("ctx") or "")
    return int(ctx.rsplit("/", 1)[1]) if re.fullmatch(r".*/-?\d+", ctx) else 0


def show(reading, fifths=0, known=()):
    """A reader's notes as "winner" in review.json has them, '0:F4/1.5': pitches named as the
    reading names them in this bar (known: {midi: name}), else by the key."""
    return " ".join(musicxml.fmt(on, m, d, musicxml.spell(m, fifths, known))
                    for on, m, d, _t in events(reading)) or "rests"


def reasons(entries, notes=None, known=()):
    """[{"code", "detail"}] of a bar: who has other notes, and the check that left it open.
    notes: the sounding notes of the reading [(onset, midi, dur)], to tell a shifted bar;
    known: {midi: name} as the reading spells its pitches in this bar."""
    out = []
    for entry in entries:
        back, other, none = opinions(entry)
        asked = len(back) + sum(len(w) for w in other.values())
        if other and not entry.get("agrees") or other and not back:
            said = "; ".join(
                f"{_list(who)}: {show(text, _fifths(entry), known)}"
                for text, who in sorted(other.items(), key=lambda x: (-len(x[1]), x[0])))
            out.append({"code": "reader.differs" if back else "reader.none_agrees",
                        "detail": (f"{len(back)} of {asked} readers have the notes of the reading; " if back
                                   else f"none of {asked} readers has the notes of the reading; ") + said
                        + ("; " + _silent_text(entry, none) if none else "")})
            most, who = min(other.items(), key=lambda x: (-len(x[1]), x[0]))
            moved = shift(events(most), notes) if notes and len(entries) == 1 and len(who) > 1 else None
            if moved:
                out.append({"code": "reader.shift",
                            "detail": f"{_list(who)}: every note {abs(moved)} staff steps "
                                      f"{'higher' if moved > 0 else 'lower'}"})
        why = str(entry.get("why") or "")
        if entry.get("agrees"):
            continue
        if why.startswith("tie:"):
            out.append({"code": "reader.tie", "detail": f"{_list(why[4:].split(','))}: the same notes, "
                                                        "but another note is tied"})
        elif why == "ledger":
            out.append({"code": "reader.ledger", "detail": "the notes read need ledger lines that the "
                                                           "detector does not see on the page"})
        elif why == "heads":
            out.append({"code": "reader.heads", "detail": "the detector counts another number of "
                                                          "noteheads in a run of equal notes"})
        elif why == "fill_bad":
            out.append({"code": "reader.fill", "detail": "the readers agree with the reading, but the "
                                                         "bar does not fill the metre"})
        elif why.startswith("homr_fill:"):
            who = [n for n in why.split(":", 1)[1].split(",") if n in NAMES]
            out.append({"code": "reader.short", "detail": "the bar is shorter than the other bars of "
                        "this part" + (f", and {_list(who)} read{'s' if len(who) == 1 else ''} a full "
                                       "bar here" if who else "")})
        elif why.startswith(("dots:", "dots2:")):
            out.append({"code": "reader.dots", "detail": "the page shows a dot behind a note that was "
                                                         "read without it"})
        elif why.startswith("ddot:"):
            out.append({"code": "reader.double_dot", "detail": "a gap is left behind a dotted value and "
                        "the short note after it: a second dot or a rest was not read"})
        elif why.startswith("breve:"):
            out.append({"code": "reader.breve", "detail": "a note read as a whole note stands between the "
                                                          "short strokes of a breve"})
        elif why.startswith("clefin:"):
            # every reader takes the reading's clef, so their agreement says nothing here
            out.append({"code": "reader.clef_inside", "detail": "the page and the reading do not have the "
                        "same clef here, after a clef inside the line: every reader stands on the "
                        "reading's clef"})
        elif why in (NO_START, DOUBT_START):
            out.append(start_reason("none" if why == NO_START else "doubt"))
        elif not other and len(back) >= 2 and why and not why.startswith("need_"):
            # a check of a newer vote rule: the readers do agree, so do not say they are too few
            out.append({"code": "reader.check", "detail": f"{len(back)} readers have the notes of the "
                                                          f"reading, but a check left the bar open ({why})"})
        elif not other:
            out.append({"code": "reader.too_few", "detail": f"only {len(back)} of {len(READERS)} readers "
                        "could confirm this bar" + ("; " + _silent_text(entry, none) if none else "")})
    return out


def counts(entries):
    """{"agree", "differ", "no_word"}: readers per bar; of several staffs the least agreed one."""
    rows = []
    for entry in entries:
        back, other, none = opinions(entry)
        rows.append((len(back), -sum(len(w) for w in other.values()), len(none)))
    a, d, n = min(rows)
    return {"agree": a, "differ": -d, "no_word": n}


def tally(found):
    """Of load()'s bars: how many have every, some or no reader's agreement."""
    c = Counter()
    for entries in found.values():
        k = counts(entries)
        c["all" if k["agree"] == len(READERS) else "none" if not k["agree"] and k["differ"] else "some"] += 1
    return {k: c[k] for k in ("all", "some", "none")}
