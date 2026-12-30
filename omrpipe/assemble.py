"""assemble: build the score from the page readings.

usage: omrpipe assemble --job DIR

Reads DIR/job.json:
  {"title": "...", "layout": "asis" | "choir", "part_names": ["Sopran", ...],
   "joins": {"5": [0, 2]},
   "pages": [{"page": 1, "takes": [{"take": 1, "image": "page/p001-t1.png",
                                    "reading": "page/p001-t1.musicxml",
                                    "layout": "page/p001-t1.layout.json"}]}]}
and writes DIR/out/score.musicxml, DIR/out/bars.json (one entry per part and bar:
where it came from and where it is on the page image, plus what happened on the way)
and DIR/out/score.json (what was inferred about the piece: parts with clef, key and
time, the systems of each page, and where the number of staffs changes with the
parts the staffs were given to). "joins" in the job overrides that last guess: from
the bar named, the staffs top to bottom are these parts (counted from 0).

A job made from a work manifest (omrpipe work) knows the page instead of guessing it:
   "staves": {"3": [[0, 1, null, 2, 3]]},   "page_bars": {"3": [5]}
says that page 3 has one system whose staffs top to bottom are parts 0, 1, an empty
staff, parts 2 and 3, and that this system has 5 bars ("skip" as the first or last
entry of a page: systems of another piece stand above or below). The staffs the reader found are
given to the parts after that, also where the reader cut a system into several files.
A page whose staffs do not add up to what was told is not used: its bars are rests,
each listed as not read. The number of bars of a system is the told one, or else the
one most staffs have; a staff with another number is cut or filled and listed.

The first take of every page is the carrier: its reading goes into the score as it is,
measure by measure. What this stage does to it:
  * all pages get one common <divisions>, the measures are numbered through, and
    attributes a later page merely repeats (same key, time, clef) are dropped;
  * layout "choir": a two-staff part becomes two parts under one bracket, and where
    one voice of a staff has a note alone (one notehead with two stems in the print)
    the other voice gets it too, so every voice is complete;
  * part names come from the job; an engine cannot know them.
Nothing is checked against a second reading here; the review stage says so.
"""
import copy
import json
import math
import os
import re
import xml.etree.ElementTree as ET
from collections import Counter
from fractions import Fraction

from . import VERSION, carry, fix, lyrics, lywriter, musicxml, vote
from .layout import Layout

NOTE_ORDER = ("grace cue chord pitch unpitched rest duration tie instrument footnote level "
              "voice type dot accidental time-modification stem notehead notehead-text staff "
              "beam notations lyric play listen").split()
STAFF_ATTRS = ("clef", "key", "time", "staff-details", "transpose", "measure-style")


class Ev:
    """One thing at a time in a measure: a note or rest, or a direction, mid-measure
    attributes etc. t and dur are in divisions."""
    __slots__ = ("t", "el", "staff", "voice", "note", "dur", "chord", "grace", "seq")

    def __init__(self, t, el, staff, voice, note, dur=0, chord=False, grace=False, seq=0):
        self.t, self.el, self.staff, self.voice, self.note = t, el, staff, voice, note
        self.dur, self.chord, self.grace, self.seq = dur, chord, grace, seq

    @property
    def midi(self):
        p = self.el.find("pitch") if self.note else None
        if p is None:
            return None
        return (12 * (int(p.findtext("octave")) + 1) + musicxml.STEP[p.findtext("step")]
                + int(float(p.findtext("alter") or 0)))


class Bar:
    """A measure taken apart: what stands before the music (print, attributes, left
    barline), the timed events, what closes it (right barline), and its length."""

    def __init__(self, meas):
        self.attrib = {k: v for k, v in meas.attrib.items() if k != "number"}
        self.lead, self.evs, self.trail = [], [], []
        self.shared = 0
        t = last_onset = reach = 0
        seen_note = False
        for i, el in enumerate(meas):
            tag = el.tag
            if not isinstance(tag, str):          # a comment between the elements
                continue
            if tag == "print":
                self.lead.append(el)
            elif tag == "barline":
                (self.lead if el.get("location") == "left" else self.trail).append(el)
            elif tag == "attributes" and t == 0 and not seen_note:
                self.lead.append(el)
            elif tag in ("backup", "forward"):
                t += int(el.findtext("duration")) * (1 if tag == "forward" else -1)
            elif tag == "note":
                chord = el.find("chord") is not None
                grace = el.find("grace") is not None
                dur = 0 if grace else int(el.findtext("duration") or 0)
                onset = last_onset if chord else t
                self.evs.append(Ev(onset, el, int(el.findtext("staff") or 1),
                                   el.findtext("voice") or "1", True, dur, chord, grace, i))
                if not chord:
                    last_onset = t
                    t += dur
                seen_note = True
            else:                                  # direction, harmony, a clef change, ...
                staff = el.findtext("staff")
                if staff is None and tag == "attributes":
                    clef = el.find("clef")
                    staff = clef.get("number") if clef is not None else None
                self.evs.append(Ev(t, el, int(staff or 1), None, False, seq=i))
            reach = max(reach, t)
        self.length = reach

    def voices(self):
        return sorted({(e.staff, _vkey(e.voice)) for e in self.evs if e.note})

    def element(self, number):
        m = ET.Element("measure", {"number": str(number), **self.attrib})
        m.extend(self.lead)
        voices = self.voices()
        if not voices:
            m.extend(e.el for e in sorted(self.evs, key=lambda e: e.seq))
            if self.length:
                m.append(_move(self.length))
        for k, (staff, vk) in enumerate(voices):
            mine = [e for e in self.evs if e.note and (e.staff, _vkey(e.voice)) == (staff, vk)]
            # what is not a note travels with the first voice of its staff
            first_of = {}
            for s, v in voices:
                first_of.setdefault(s, (s, v))
            mine += [e for e in self.evs if not e.note
                     and first_of.get(e.staff, voices[0]) == (staff, vk)]
            cursor = 0
            for e in sorted(mine, key=lambda e: (e.t, e.note, e.seq)):
                if e.note and e.chord:
                    m.append(e.el)
                    continue
                if e.t != cursor:
                    m.append(_move(e.t - cursor))
                    cursor = e.t
                m.append(e.el)
                cursor += e.dur
            if k < len(voices) - 1:
                if cursor:
                    m.append(_move(-cursor))
            elif cursor < self.length:
                m.append(_move(self.length - cursor))
        m.extend(self.trail)
        return m

    def bbox(self):
        """The box around the notes of this bar on the page image, or None."""
        pts = [p for p in (musicxml._position(e.el)[0] for e in self.evs if e.note) if p]
        if not pts:
            return None
        return [min(x for x, _ in pts), min(y for _, y in pts),
                max(x for x, _ in pts), max(y for _, y in pts)]


def _vkey(v):
    return (0, int(v), "") if str(v).isdigit() else (1, 0, str(v))


def _move(n):
    el = ET.Element("forward" if n > 0 else "backup")
    ET.SubElement(el, "duration").text = str(abs(n))
    return el


def _order_note(el):
    rank = {name: i for i, name in enumerate(NOTE_ORDER)}
    el[:] = sorted(el, key=lambda c: rank.get(c.tag, len(rank)))


def _set(el, tag, text):
    child = el.find(tag)
    if child is None:
        child = ET.SubElement(el, tag)
    child.text = text


def rescale(part, target):
    """Give a part the divisions `target` (a common multiple of all it uses)."""
    cur = 1
    for meas in part.findall("measure"):
        for el in meas:
            if el.tag == "attributes":
                d = el.find("divisions")
                if d is not None:
                    cur = int(d.text)
                    d.text = str(target)
            elif el.tag in ("note", "backup", "forward"):
                d = el.find("duration")
                if d is not None:
                    v = Fraction(int(d.text) * target, cur)
                    if v.denominator != 1:
                        raise ValueError(f"duration {d.text}/{cur} does not fit divisions {target}")
                    d.text = str(v.numerator)


def split_staves(bars, nstaves):
    """A part of several staves -> one list of Bars per staff, voices numbered from 1."""
    out = []
    for s in range(1, nstaves + 1):
        mine = []
        for bar in bars:
            b = copy.copy(bar)
            b.lead, b.evs, b.trail = [], [], [copy.deepcopy(x) for x in bar.trail]
            for el in bar.lead:
                el = copy.deepcopy(el)
                if el.tag == "attributes":
                    _staff_attributes(el, s)
                    if not len(el):
                        continue
                b.lead.append(el)
            for e in bar.evs:
                if e.staff != s:
                    continue
                for st in e.el.findall("staff"):
                    e.el.remove(st)
                if e.el.tag == "attributes":
                    _staff_attributes(e.el, s)
                b.evs.append(Ev(e.t, e.el, 1, e.voice, e.note, e.dur, e.chord, e.grace, e.seq))
            mine.append(b)
        names = sorted({_vkey(e.voice) for b in mine for e in b.evs if e.note})
        number = {k: str(i + 1) for i, k in enumerate(names)}
        for b in mine:
            for e in b.evs:
                if e.note:
                    e.voice = number[_vkey(e.voice)]
                    _set(e.el, "voice", e.voice)
                    _order_note(e.el)
        out.append(mine)
    return out


def _staff_attributes(el, staff):
    """Keep of an <attributes> element what applies to one staff of the part."""
    for child in list(el):
        if child.tag in ("staves", "part-symbol"):
            el.remove(child)
        elif child.tag in STAFF_ATTRS:
            number = child.get("number")
            if number is None and child.tag == "clef":
                number = "1"
            if number is not None and int(number) != staff:
                el.remove(child)
            else:
                child.attrib.pop("number", None)


def complete_voices(bars):
    """Two voices on a staff: give each voice the notes the other one has alone (in the
    print: one notehead with two stems, or two notes on one stem). Rests are not
    copied; the gap they leave is the shared rest. Returns the number of notes added
    or moved, and the number of chords of three or more notes that were left alone."""
    voices = sorted({_vkey(e.voice) for b in bars for e in b.evs if e.note})
    if len(voices) != 2:
        return 0, 0
    upper, lower = (str(v[1]) for v in voices)
    changed = unclear = 0
    for bar in bars:
        new = []
        for voice, other in ((upper, lower), (lower, upper)):
            theirs = [e for e in bar.evs if e.note and e.voice == other and not e.grace]
            groups = {}
            for e in bar.evs:
                if e.note and e.voice == voice and not e.grace and e.midi is not None:
                    groups.setdefault(e.t, []).append(e)
            for t, group in sorted(groups.items()):
                if any(o.t <= t < o.t + o.dur for o in theirs):
                    continue
                if len(group) == 1:
                    e = group[0]
                    el = copy.deepcopy(e.el)
                    new.append(Ev(t, el, e.staff, other, True, e.dur, False, False,
                                  COPIED + len(new)))
                elif len(group) == 2:
                    # two notes on one stem: the far one belongs to the other voice
                    e = (min if voice == upper else max)(group, key=lambda g: g.midi)
                    keep = group[0] if e is group[1] else group[1]
                    for x in (e, keep):
                        for c in x.el.findall("chord"):
                            x.el.remove(c)
                        x.chord = False
                    e.voice = other
                else:
                    unclear += 1
                    continue
                changed += 1
        bar.evs += new
        bar.shared += len(new)
        for e in bar.evs:
            if e.note:
                _set(e.el, "voice", e.voice)
                if e.midi is not None and not e.grace:
                    _set(e.el, "stem", "up" if e.voice == upper else "down")
                _order_note(e.el)
    return changed, unclear


def _no_comment(xml):
    return re.sub(rb"<!--.*?-->|\s+", b"", xml)


STATE_TAGS = ("divisions", "staves", "part-symbol", "key", "time", "clef")


def _drop_repeated(bar, state):
    """Remove from the head of a bar the attributes that only repeat the current
    state (a later page starts with clef, key and time again)."""
    carried = getattr(bar, "carried", ())
    for el in list(bar.lead):
        if el.tag != "attributes":
            continue
        for child in list(el):
            key = (child.tag, child.get("number"))
            sig = ET.tostring(child)
            if child.tag in STATE_TAGS:
                # what _carry_state put there is the same also where only the reader's
                # comment on it (how sure it was of a clef) differs
                if state.get(key) == sig or (key in state and any(child is c for c in carried)
                                             and _no_comment(state[key]) == _no_comment(sig)):
                    el.remove(child)
                else:
                    state[key] = sig
        if not len(el):
            bar.lead.remove(el)
    # a change inside the bar is what the next line starts from: a clef that goes back
    # there to the one before the change repeats nothing
    for ev in sorted(bar.evs, key=lambda e: e.seq):
        if ev.el.tag == "attributes":
            for child in ev.el:
                if child.tag in STATE_TAGS:
                    state[(child.tag, child.get("number"))] = ET.tostring(child)


def _rest_bar(length):
    """A bar of the given length for a part that a page does not show."""
    m = ET.Element("measure", {"number": "0"})
    n = ET.SubElement(m, "note")
    ET.SubElement(n, "rest", {"measure": "yes"})
    ET.SubElement(n, "duration").text = str(length)
    ET.SubElement(n, "voice").text = "1"
    return Bar(m)


class Part:
    def __init__(self, bars, name="", nstaves=1):
        self.bars, self.name, self.nstaves, self.state = bars, name, nstaves, {}


def _read_parts(root, div):
    """The parts of one MusicXML file as Parts of Bars, in the common divisions."""
    declared = [p.findtext("part-name") or "" for p in root.iter("score-part")]
    out = []
    for pi, part in enumerate(root.findall("part")):
        rescale(part, div)
        bars = [Bar(m) for m in part.findall("measure")]
        while len(bars) > 1 and not any(e.note for e in bars[-1].evs):
            bars.pop()             # an empty measure an engine leaves after a closing repeat sign
        nstaves = max([int(x.text) for x in part.iter("staves")] + [1])
        if nstaves == 1:
            # no staff numbers in a one-staff part: a part with some notes numbered and
            # some not is engraved on two staffs
            bars = split_staves(bars, 1)[0]
        out.append(Part(bars, declared[pi] if pi < len(declared) else "", nstaves))
    return out


def _flatten(parts):
    """One part per staff."""
    out = []
    for part in parts:
        if part.nstaves > 1:
            # split_staves copies each bar: its take, layout and takes go with every staff
            out += [Part(bars) for bars in split_staves(part.bars, part.nstaves)]
        else:
            out.append(part)
    return out


def _split_rows(rows, flags, before, after):
    """The rows (and flags) of the bars placed so far, after _flatten made one part per staff of the parts:
    they name parts by number, and a part with two staffs moves every part below it.

    A row of a part with two staffs becomes one row per staff. A staff that the bar's reading does not
    have is not shown there (a page that printed the part on one staff: the lower staff has no row with
    "shown", or the page would count a bar that is not on it). What the reading has is the number of
    staffs its part was read with (bar.staffs), not whether the staff holds notes: a printed staff for
    which the engine wrote nothing is an empty bar read, and stays open to whoever looks at the rows.
    A bar that filled a part up has no reading; its rows say for either staff what the row said.
    A flag on such a part is said once per staff, in the order of the staffs: what it says (bars
    missing and filled with rests, bars that are not where they belong) holds for each of them, and
    whoever reads flags looks a part up by its one number."""
    base, n = [], 0
    for part in before:
        base.append(n)
        n += max(1, part.nstaves)
    moved = []
    for f in flags:
        if "part" not in f:
            moved.append(f)
            continue
        old = before[f["part"] - 1]
        f["part"] = base[f["part"] - 1] + 1
        moved.append(f)
        moved += [{**f, "part": f["part"] + s} for s in range(1, max(1, old.nstaves))]
    flags[:] = moved
    out = []
    for r in rows:
        old = before[r["part"] - 1]
        if old.nstaves <= 1:
            out.append({**r, "part": base[r["part"] - 1] + 1})
            continue
        staffs = [after[base[r["part"] - 1] + s].bars[r["bar"] - 1] for s in range(old.nstaves)]
        printed = getattr(staffs[0], "staffs", old.nstaves)
        for s, bar in enumerate(staffs):
            lay = getattr(bar, "lay", None)
            system, staff, box = _bar_place(bar, lay)
            out.append({**r, "part": base[r["part"] - 1] + s + 1, "system": system, "staff": staff, "bbox": box,
                        "space": _space(lay, system, staff),
                        "notes": sum(1 for e in bar.evs if e.note and e.midi is not None),
                        "shared": bar.shared, "signals": _signals(bar),
                        "shown": bool(r["shown"]) and s < printed})
    rows[:] = out


def _slots(small, large):
    """Where the parts of a system with fewer staffs go among the parts of the larger
    one when nothing else is known: outer staffs stay outer (the top voice stays on
    top, the bass at the bottom), the rest fill from the top."""
    if small >= large:
        return list(range(small))
    return list(range(small - 1)) + [large - 1] if small > 1 else [0]


def _bar_place(bar, lay):
    """(system, staff, box) of a bar on the page from its note positions."""
    pts = [p for p in (musicxml._position(e.el)[0] for e in bar.evs if e.note) if p]
    if not pts:
        return None, None, None
    box = [min(x for x, _ in pts), min(y for _, y in pts), max(x for x, _ in pts), max(y for _, y in pts)]
    if lay is None:
        return None, None, box
    votes = {}
    for x, y in pts:
        where = lay.locate(x, y)
        if where:
            votes[where] = votes.get(where, 0) + 1
    if not votes:
        return None, None, box
    system, staff = max(sorted(votes), key=votes.get)
    return system, staff, lay.bar_box(system, staff, box[0], box[2]) or box


def _space(lay, system, staff):
    """The distance of two staff lines where the bar stands, in pixels of the page (None
    without a layout): the size of a notehead, for whoever marks one on the page."""
    for si, ti, _top, _bottom, _left, _right, space in (lay.staffs if lay else []):
        if (si, ti) == (system, staff):
            return round(space)
    return None


SIGNS = (("head", lambda v: v in ("shared", "none"), "homr.head_{}"),
         ("off", lambda v: v not in ("0", "-0"), "homr.pitch_off_head"),
         ("pp", lambda v: float(v) < 0.8, "homr.pitch_unsure"),
         ("pr", lambda v: float(v) < 0.8, "homr.rhythm_unsure"),
         ("tuplet", lambda v: True, "homr.tuplet_{}"),       # made or taken away by the tuplet repair
         ("staff", lambda v: v == "head", "homr.staff_moved"))   # read on the other staff of the system,
                                                                 # put on the one its notehead lies in


def _signals(bar):
    """What the reader itself was unsure about in this bar: one entry per note that
    carries at least one sign (see homr/self_check.py), with its place."""
    out = []
    for e in bar.evs:
        if not e.note or e.midi is None:
            continue
        check = musicxml.self_check(e.el)
        codes = [code.format(check[key]) for key, bad, code in SIGNS if key in check and bad(check[key])]
        if codes:
            pos = musicxml._position(e.el)[0]
            pitch = e.el.find("pitch")
            alter = int(float(pitch.findtext("alter") or 0))
            name = pitch.findtext("step") + ("#" * alter if alter > 0 else "b" * -alter) + pitch.findtext("octave")
            out.append({"codes": codes, "note": name,
                        "x": pos[0] if pos else None, "y": pos[1] if pos else None,
                        "detail": " ".join(f"{k}={v}" for k, v in sorted(check.items()))})
    return out


COPIED = 10 ** 6          # seq of notes complete_voices added: not in the engine's reading


def _manifest(parts, rows, job, div, carried=None):
    """What the checker needs to look at every bar on its page image: per page the
    bars of each staff with clef, key and the notes as the reader gave them (format:
    e11_homr_check.py --manifest). Notes this stage copied into a second voice are
    left out; the checker judges the reading, not our completion of it.
    Every note has its "onset" (quarters from the start of the bar, as the reading has
    it): the reader job rebuilds the reading's bar from this file, and without onsets a
    second voice that enters inside the bar stood on its first beat there (Taize photos:
    123 of 1,229 bars, 23 Dec 2026).
    carried ({(page, take): [[mark | None per staff] per system]}, carry.load): a bar on a
    line that prints no clef gets the line's mark as "start" (carry.py): the clef and key
    carried from an earlier system, or that there is none. Only one-staff bars get it, and
    lines that print their clef none, so a print that repeats its clefs has the manifest
    it always had."""
    images = {(p["page"], t["take"]): t["image"] for p in job["pages"] for t in p.get("takes", [])}
    where = {(r["part"], r["bar"]): (r["page"], r["take"]) for r in rows if r["shown"]}
    lines = {(r["part"], r["bar"]): (r["system"], r["staff"]) for r in rows if r["shown"]}

    def start_of(place, key):
        system, staff = lines.get(key, (None, None))
        marks = (carried or {}).get(place)
        if marks is None or system is None or staff is None:
            return None
        try:
            return marks[system][staff]
        except IndexError:
            return None
    pages = {}
    for pi, part in enumerate(parts):
        clef, key = {}, 0
        for k, bar in enumerate(part.bars):
            def attributes(el):
                nonlocal key
                for c in el.findall("clef"):
                    clef[int(c.get("number", "1"))] = musicxml._clef(c)
                for c in el.findall("key"):
                    key = int(c.findtext("fifths") or 0)
            for el in bar.lead:
                if el.tag == "attributes":
                    attributes(el)
            staffs = {}
            for e in sorted(bar.evs, key=lambda e: e.seq):
                if not e.note:
                    if e.el.tag == "attributes":
                        attributes(e.el)
                    continue
                if e.seq >= COPIED or e.grace:
                    continue
                pos = musicxml._position(e.el)[0]
                pitch = e.el.find("pitch")
                entry = staffs.setdefault(e.staff, {"clef": clef.get(e.staff, clef.get(1, "G2")),
                                                    "key": key, "notes": []})
                entry["notes"].append({
                    "x": pos[0] if pos else None, "y": pos[1] if pos else None,
                    "rest": pitch is None,
                    "step": pitch.findtext("step") if pitch is not None else None,
                    "alter": int(float(pitch.findtext("alter") or 0)) if pitch is not None else 0,
                    "octave": int(pitch.findtext("octave")) if pitch is not None else None,
                    "dur": str(Fraction(e.dur, div)), "onset": str(Fraction(e.t, div)),
                    "voice": e.voice, "chord": e.chord,
                    "tie": any(t.get("type") == "start" for t in e.el.findall("tie"))})
            place = where.get((pi + 1, k + 1))
            if place not in images:
                continue
            start = start_of(place, (pi + 1, k + 1)) if len(staffs) == 1 else None
            for staff, entry in sorted(staffs.items()):
                if start:
                    entry["start"] = start
                # a bar of rests only goes to "empty": the checker has nothing to look at
                # there, the map reader does (it may read notes homr did not)
                which = 0 if any(not n["rest"] for n in entry["notes"]) else 1
                pages.setdefault(images[place], ([], []))[which].append(
                    {"id": f"P{pi + 1}/s{staff}/b{k + 1}", **entry})
    out = {"version": 1, "pages": [{"image": os.path.join("..", image), "bars": bars}
                                   for image, (bars, _empty) in sorted(pages.items()) if bars]}
    empty = [{"image": os.path.join("..", image), "bars": bars}
             for image, (_bars, bars) in sorted(pages.items()) if bars]
    if empty:
        out["empty"] = empty
    return out


def _time_of(bar):
    for el in bar.lead:
        if el.tag == "attributes" and el.find("time") is not None:
            t = el.find("time")
            return int(t.findtext("beats")), int(t.findtext("beat-type"))
    return None


def _reconcile_time(parts, div, flags):
    """An engine that sees no time signature guesses one from a few bars. Where the
    piece later shows another signature and the bars before it fit that one better,
    the later one holds from the start."""
    if not parts or not parts[0].bars:
        return
    changes = [(i, _time_of(b)) for i, b in enumerate(parts[0].bars) if _time_of(b)]
    if len(changes) < 2 or changes[0][0] != 0:
        return
    (_, first), (at, second) = changes[0], changes[1]
    length = lambda t: Fraction(4 * t[0], t[1]) * div
    lens = [b.length for b in parts[0].bars[:at]]
    if first == second or sum(n == length(second) for n in lens) <= sum(n == length(first) for n in lens):
        return
    for part in parts:
        for i in (0, at):
            for el in list(part.bars[i].lead) if i < len(part.bars) else []:
                t = el.find("time") if el.tag == "attributes" else None
                if t is None:
                    continue
                if i == 0:
                    t.find("beats").text, t.find("beat-type").text = str(second[0]), str(second[1])
                else:
                    el.remove(t)
                    if not len(el):
                        part.bars[i].lead.remove(el)
    flags.append({"code": "attr.time_uncertain", "bar": 1,
                  "detail": f"read as {first[0]}/{first[1]} at the start and {second[0]}/{second[1]} "
                            f"from bar {at + 1}; the first bars fit {second[0]}/{second[1]}, so that is used"})


CLOSING = ("light-heavy", "heavy-heavy", "heavy")


def _second_reader(parts, rows, job, base, div, flags):
    """Lay the second reader's bars beside the carrier's (vote.py) and note in every
    row whether it agrees. Returns what score.json says about it, or None."""
    results, engine, disputed = {}, None, {}
    for page in job["pages"]:
        take = next((t for t in page.get("takes", []) if t.get("second")), None)
        if not take:
            continue
        engine = take.get("second_engine", "second reader")
        paths = [os.path.join(base, p) for p in take["second"] if os.path.exists(os.path.join(base, p))]
        mine = [r for r in rows if r["page"] == page["page"] and r["shown"]]
        if not paths or not mine:
            continue
        if any(r["system"] is None for r in mine):
            flags.append({"code": "vote.second_reader_layout", "page": page["page"],
                          "detail": "the page has no layout, so the second reading cannot be laid beside it"})
            continue
        carrier = []
        for system in sorted({r["system"] for r in mine}):
            block = []
            for part in sorted({r["part"] for r in mine if r["system"] == system}):
                n = parts[part - 1].nstaves
                bars = []
                for r in sorted((r for r in mine if (r["system"], r["part"]) == (system, part)),
                                key=lambda r: r["bar"]):
                    keys = [[] for _ in range(n)]
                    for e in parts[part - 1].bars[r["bar"] - 1].evs:
                        if e.note and e.midi is not None and not e.grace and e.seq < COPIED and not any(
                                t.get("type") == "stop" for t in e.el.findall("tie")):
                            keys[min(n, e.staff) - 1].append((Fraction(e.t, div), e.midi, Fraction(e.dur, div)))
                    bars.append((r["bar"], [tuple(sorted(k)) for k in keys]))
                block.append((part, n, bars))
            carrier.append((system, block))
        try:
            second = vote.second_systems(paths)
        except (OSError, ValueError, KeyError, ET.ParseError) as e:
            flags.append({"code": "engine.failed", "page": page["page"],
                          "detail": f"the second reading could not be read ({type(e).__name__})"})
            continue
        found, notes, apart = vote.compare_page(carrier, second)
        results.update(found)
        disputed.update({(page["page"], system): n for system, n in apart.items()})
        for note in notes:
            flags.append({"code": "vote.second_reader_layout", "page": page["page"],
                          "detail": f"{engine}: {note}"})
    if engine is None:
        return None
    share, out = vote.gate(results, range(1, len(parts) + 1))
    for r in rows:
        if (r["part"], r["bar"]) in results:
            agrees, text = results[(r["part"], r["bar"])]
            r["second"] = {"agrees": agrees, "reading": text, "used": r["part"] not in out}
    if set(share) - out:
        # a second reader that reads this score well enough to count sees another number
        # of staffs in a system: one of the two has misread the system, and every bar of
        # it is in doubt
        for r in rows:
            if r["shown"] and (r["page"], r["system"]) in disputed:
                theirs, ours = disputed[(r["page"], r["system"])]
                r["system_disputed"] = (f"{engine} sees {theirs} staffs in this system, the first "
                                        f"reader {ours}")
        # where it sees more staffs, the parts that have no staff of their own there
        # stand in the score as rests: most likely they were not read
        for (page_no, system), (theirs, ours) in sorted(disputed.items()):
            here = [r for r in rows if r["shown"] and (r["page"], r["system"]) == (page_no, system)]
            if theirs <= ours or not here:
                continue
            for part in range(1, len(parts) + 1):
                if any(r["part"] == part for r in here):
                    continue
                for bar in sorted({r["bar"] for r in here}):
                    flags.append({"code": "layout.part_not_read", "part": part, "bar": bar,
                                  "page": page_no, "risk": 0.6,
                                  "detail": f"this part has only rests here, and {engine} sees {theirs} "
                                            f"staffs in this system where the first reader read {ours}"})
    for part in sorted(out):
        flags.append({"code": "engine.gated_out", "part": part,
                      "detail": f"{engine} agrees with the first reader in {round(float(share[part]) * 100)} % "
                                f"of the bars of this part (less than {round(vote.GATE * 100)} %); "
                                "its reading is not used for this part"})
    return {"engine": engine, "compared": len(results),
            "agreement": {f"P{p}": round(float(s), 4) for p, s in sorted(share.items())},
            "not_used_for": [f"P{p}" for p in sorted(out)]}


def _apply_fixes(parts, rows, fixes, div, flags):
    """Replace the notes of the bars the user wrote out by hand ({"P2:5": "F3/1 ..."}).
    The new notes get places on the page from the notes they replace, so that lyrics
    and crops still find the bar. A correction that cannot be read is reported and
    the bar stays as read."""
    for key, text in sorted((fixes or {}).items()):
        m = re.fullmatch(r"P(\d+):(\d+)", key)
        row = m and next((r for r in rows if (r["part"], r["bar"]) == (int(m[1]), int(m[2]))), None)
        if not row:
            flags.append({"code": "asm.fix_not_applied",
                          "detail": f"correction '{key}': there is no such part and bar"})
            continue
        bar = parts[row["part"] - 1].bars[row["bar"] - 1]
        old = sorted((e.t, musicxml._position(e.el)[0]) for e in bar.evs
                     if e.note and e.midi is not None and musicxml._position(e.el)[0])

        def place(quarters, old=old):
            if not old:
                return None
            t = quarters * div
            before = [o for o in old if o[0] <= t]
            after = [o for o in old if o[0] > t]
            if before and before[-1][0] == t or not after:
                return before[-1][1] if before else after[0][1]
            if not before:
                return after[0][1]
            (t0, p0), (t1, p1) = before[-1], after[0]
            share = float((t - t0) / (t1 - t0))
            return (round(p0[0] + share * (p1[0] - p0[0])), round(p0[1] + share * (p1[1] - p0[1])))
        try:
            written = fix.parse(text)
            new = fix.notes(written, div, place)
        except ValueError as e:
            flags.append({"code": "asm.fix_not_applied", "part": row["part"], "bar": row["bar"],
                          "detail": f"correction '{key}': {e}; the bar stays as read"})
            continue
        # a line names every pitch in full: G4 is G natural, also where the key signature
        # has G sharp. Easily forgotten when the line is typed from the page.
        signature = _state_before(parts[row["part"] - 1], row["bar"]).get(("key", None))
        fifths = int(signature.findtext("fifths") or 0) if signature is not None else 0
        altered = "FCGDAEB"[:fifths] if fifths > 0 else "BEADGCF"[:-fifths]
        plain = sorted({f"{step}{octave}" for voice in written for pitches, _d, _t in voice
                        if isinstance(pitches, list) for step, alter, octave in pitches
                        if alter == 0 and step in altered})
        if plain:
            sign = "#" if fifths > 0 else "b"
            flags.append({"code": "fix.natural_in_key", "part": row["part"], "bar": row["bar"], "risk": 0.3,
                          "detail": f"the line written for this bar has {', '.join(plain)} without a sign, "
                                    f"and the key signature has {', '.join(sorted({x[0] + sign for x in plain}))}: "
                                    f"it is written as a natural. If the page has no natural sign there, "
                                    f"write {', '.join(x[0] + sign + x[1:] for x in plain)} in the line"})
        bar.evs = [e for e in bar.evs if not e.note] + [
            Ev(t, el, 1, voice, True, dur, chord, False, 10 + i)
            for i, (t, el, voice, dur, chord) in enumerate(new)]
        bar.length = max([bar.length] + [t + dur for t, _el, _v, dur, _c in new])
        row.update({"fixed": text, "signals": [], "shared": 0,
                    "notes": sum(1 for e in bar.evs if e.note and e.midi is not None)})
        row.pop("takes", None)


def _bar_key(bar, div):
    """The sounding notes of a bar as the reader gave them: sorted (onset, pitch, duration)."""
    return tuple(sorted((Fraction(e.t, div), e.midi, Fraction(e.dur, div)) for e in bar.evs
                        if e.note and e.midi is not None and not e.grace and e.seq < COPIED
                        and not any(t.get("type") == "stop" for t in e.el.findall("tie"))))


def _hold_takes_against(sections, others, page_no, div, flags):
    """Compare the carrier take of a page with its other takes, bar by bar. Takes are
    photos of the same print read by the same engine: where they agree nothing is
    gained, where they differ one of them is wrong, and the bar is listed with every
    take's reading. A bar is taken from another take only where more takes share that
    reading than any other; with two takes the carrier's bar stays. (Choosing by the
    reader's own doubts was tried on the bench: of a clean and a degraded take of one
    page, 36 and 21 of 43 notes right alone, the mix had 29.)"""
    shape = [[len(part.bars) for part in block] for block, _u in sections]
    for _doubt, number, _t, _lay, theirs in others:
        if [[len(part.bars) for part in block] for block, _u in theirs] != shape:
            flags.append({"code": "vote.takes_disagree", "page": page_no,
                          "detail": f"take {number} shows another number of parts or bars than the "
                                    "take used; it is not compared bar by bar"})
    same = [(number, theirs) for _d, number, _t, _lay, theirs in others
            if [[len(part.bars) for part in block] for block, _u in theirs] == shape]
    if not same:
        return
    for si, (block, _u) in enumerate(sections):
        for pi, part in enumerate(block):
            for bi, bar in enumerate(part.bars):
                cands = [bar] + [theirs[si][0][pi].bars[bi] for _n, theirs in same]
                keys = [_bar_key(c, div) for c in cands]
                if len(set(keys)) == 1:
                    continue
                counts = {k: keys.count(k) for k in keys}
                top = max(counts.values())
                leaders = [k for k in counts if counts[k] == top]
                best = bar
                if len(leaders) == 1 and keys[0] != leaders[0]:
                    best = min((c for c, k in zip(cands, keys) if k == leaders[0]), key=lambda c: c.take)
                best.takes = {"used": best.take, "carrier": bar.take,
                              "readings": {str(c.take): vote.fmt(k) for c, k in zip(cands, keys)}}
                part.bars[bi] = best


def _attach_lyrics(parts, rows, texts, flags):
    """Put the lyric lines read on each page onto the notes of the staff above them:
    a <lyric> per syllable on the upper voice. Returns one report entry per line."""
    report = []
    for page_no, text in texts:
        wordset = lyrics.word_list(text.get("lang", "deu"))
        open_word = {}
        for band in sorted(text.get("bands", []), key=lambda b: (b["system"], b["staff"])):
            mine = sorted((r for r in rows if r["shown"] and (r["page"], r["system"], r["staff"])
                           == (page_no, band["system"], band["staff"])), key=lambda r: (r["part"], r["bar"]))
            if not mine:
                flags.append({"code": "lyrics.no_staff", "page": page_no,
                              "detail": f"text below staff {band['staff'] + 1} of system "
                                        f"{band['system'] + 1}, but no bars were read there"})
                continue
            part = mine[0]["part"]
            carriers = []                          # (x, note element, bar number)
            for r in mine:
                if r["part"] != part:
                    continue
                bar = parts[part - 1].bars[r["bar"] - 1]
                voices = sorted({_vkey(e.voice) for e in bar.evs if e.note})
                for e in sorted(bar.evs, key=lambda e: (e.t, e.seq)):
                    if not e.note or e.midi is None or e.grace or e.chord or _vkey(e.voice) != voices[0]:
                        continue
                    if any(t.get("type") == "stop" for t in e.el.findall("tie")):
                        continue
                    pos = musicxml._position(e.el)[0]
                    if pos:
                        carriers.append((pos[0], e.el, r["bar"]))
            xs = [c[0] for c in carriers]
            for line in band["lines"]:
                verse = line["verse"]
                placed, problems, open_word[verse] = lyrics.place_line(
                    line["words"], xs, wordset, open_word.get(verse, False))
                for s in placed:
                    el = carriers[s["note"]][1]
                    lyric = ET.SubElement(el, "lyric", {"number": str(verse)})
                    ET.SubElement(lyric, "syllabic").text = s["syllabic"]
                    ET.SubElement(lyric, "text").text = s["text"]
                    _order_note(el)
                wx = [w[k] for w in line["words"] for k in ("x0", "x1")]
                report.append({"page": page_no, "system": band["system"], "staff": band["staff"],
                               "part": part, "verse": verse, "numbered": line["numbered"],
                               "first_bar": carriers[0][2] if carriers else None,
                               "last_bar": carriers[-1][2] if carriers else None,
                               # as put on the notes, and as the text reader had it
                               "text": musicxml.lyric_text([(0, 0, 0, s["text"], s["syllabic"])
                                                            for s in placed]),
                               "read": " ".join(w["text"] for w in line["words"]),
                               "conf": line["conf"], "syllables": len(placed), "notes": len(xs),
                               "problems": problems,
                               "bbox": [min(wx), line["y"] - 30, max(wx), line["y"] + 30] if wx else None})
    return report


def _check_time(bars, piece, div, flags):
    """Most bars of a stretch are as long as its time signature says. Where they are
    not, the signature was most likely not read (a new piece under the old one)."""
    current, run = None, []

    def close(first):
        if current and len(run) >= 3:
            want = Fraction(4 * current[0], current[1]) * div
            common = max(sorted(set(run)), key=run.count)
            if common != want and run.count(common) * 2 > len(run):
                flags.append({
                    "code": "attr.time_uncertain", "bar": first,
                    "detail": f"the time signature in force is {current[0]}/{current[1]}, but "
                              f"{run.count(common)} of {len(run)} bars from here are "
                              f"{Fraction(common, div)} quarters long"})
    first = piece["first_bar"]
    for i in range(piece["first_bar"] - 1, piece["last_bar"]):
        t = _time_of(bars[i])
        if t:
            close(first)
            current, run, first = t, [], i + 1
        elif current is None and i > 0:
            # a piece that starts without a signature of its own keeps the one before
            for b in reversed(bars[:i]):
                if _time_of(b):
                    current = _time_of(b)
                    break
        run.append(bars[i].length)
    close(first)


def _piece_starts(parts):
    """Bar indices where a piece starts: after a closing barline, when the next bar
    brings a new key or time (repeated attributes were dropped before, so what is
    left is a change). A song that is sung round and round ends with a repeat sign
    instead: that closes a piece too where the new key or time stands at the start of
    a new line (a songbook page with two songs; inside a line it is a new section)."""
    starts, bars = [0], parts[0].bars
    for i in range(len(bars) - 1):
        closing = any(el.tag == "barline" and el.findtext("bar-style") in CLOSING
                      for el in bars[i].trail)
        repeated = any(el.tag == "barline" and el.find("repeat") is not None
                       and el.find("repeat").get("direction") == "backward" for el in bars[i].trail)
        new_line = any(el.tag == "print" and "yes" in (el.get("new-system"), el.get("new-page"))
                       for el in bars[i + 1].lead)
        change = any(el.tag == "attributes" and (el.find("key") is not None or el.find("time") is not None)
                     for el in bars[i + 1].lead)
        if change and (closing or repeated and new_line):
            starts.append(i + 1)
    return starts


def _state_before(part, lo):
    """The clef(s), key, time and divisions in force at bar index lo, as elements."""
    state = {}
    for bar in part.bars[:lo]:
        for el in bar.lead + [e.el for e in sorted(bar.evs, key=lambda e: e.seq) if not e.note]:
            if el.tag == "attributes":
                for child in el:
                    if child.tag in ("divisions", "key", "time", "clef", "staves", "part-symbol"):
                        state[(child.tag, child.get("number"))] = child
    return state


def _build_root(parts, names, header, title, group, lo, hi):
    """The bars lo..hi-1 of all parts as a score. A score that starts in the middle
    gets the clef, key and time that were in force there."""
    root = ET.Element("score-partwise", {"version": "4.0"})
    if title:
        ET.SubElement(ET.SubElement(root, "work"), "work-title").text = title
    enc = ET.SubElement(ET.SubElement(root, "identification"), "encoding")
    for software in sorted({s.text for s in header.iter("software") if s.text}):
        ET.SubElement(enc, "software").text = software
    ET.SubElement(enc, "software").text = f"omr-service {VERSION}"
    if header.find("defaults") is not None:
        root.append(copy.deepcopy(header.find("defaults")))
    plist = ET.SubElement(root, "part-list")
    if group:
        g = ET.SubElement(plist, "part-group", {"type": "start", "number": "1"})
        ET.SubElement(g, "group-symbol").text = "bracket"
        ET.SubElement(g, "group-barline").text = "yes"
    for i, name in enumerate(names):
        ET.SubElement(ET.SubElement(plist, "score-part", {"id": f"P{i + 1}"}), "part-name").text = name
    if group:
        ET.SubElement(plist, "part-group", {"type": "stop", "number": "1"})
    order = ("divisions", "key", "time", "staves", "part-symbol", "clef")
    for i, part in enumerate(parts):
        el = ET.SubElement(root, "part", {"id": f"P{i + 1}"})
        for k, bar in enumerate(part.bars[lo:hi]):
            measure = bar.element(k + 1)
            if k == 0 and lo:
                own = {(c.tag, c.get("number")) for a in measure.findall("attributes") for c in a}
                missing = [copy.deepcopy(c) for key, c in sorted(
                    _state_before(part, lo).items(), key=lambda kv: (order.index(kv[0][0]), kv[0][1] or ""))
                    if key not in own]
                if missing:
                    first = measure.find("attributes")
                    if first is None:
                        first = ET.Element("attributes")
                        prints = len(measure.findall("print"))
                        measure.insert(prints, first)
                    first[:] = sorted(missing + list(first), key=lambda c: order.index(c.tag)
                                      if c.tag in order else len(order))
            el.append(measure)
    return root


def _mode(counts):
    """The most frequent value; of equally frequent ones the larger."""
    c = Counter(counts)
    return max(c, key=lambda v: (c[v], v))


def _spec_ok(spec, nparts):
    if not isinstance(spec, list) or not spec:
        return False
    for system in spec:
        if not isinstance(system, list) or not system:
            return False
        named = [x for x in system if x is not None]
        if any(not isinstance(x, int) or isinstance(x, bool) or not 0 <= x < nparts for x in named) \
                or len(set(named)) != len(named):
            return False
    return True


def _carry_state(part, lo, bar):
    """A system cut out of the middle of a file: its first bar gets the divisions,
    clef, key and time that were in force there and that it does not set itself. The
    bars above it may not be in the score (another piece on the page, in another key
    and time) or not in this part (a staff that joins at a later system). What only
    repeats the state of the part is dropped again by _drop_repeated."""
    order = ("divisions", "key", "time", "staves", "part-symbol", "clef")
    own = {(c.tag, c.get("number")) for el in bar.lead if el.tag == "attributes" for c in el}
    missing = [copy.deepcopy(c) for key, c in sorted(
        _state_before(part, lo).items(), key=lambda kv: (order.index(kv[0][0]), kv[0][1] or ""))
        if key not in own]
    if not missing:
        return
    first = next((el for el in bar.lead if el.tag == "attributes"), None)
    if first is None:
        first = ET.Element("attributes")
        bar.lead.insert(sum(1 for el in bar.lead if el.tag == "print"), first)
    first[:] = sorted(missing + list(first), key=lambda c: order.index(c.tag)
                      if c.tag in order else len(order))
    bar.carried = getattr(bar, "carried", []) + missing


def _marked_systems(block, n):
    """Bars per system after the system breaks a file marks itself (<print
    new-system>), or None where its parts differ in length or it marks another number
    of systems than n."""
    total = len(block[0].bars)
    if any(len(part.bars) != total for part in block):
        return None
    starts = sorted({0} | {b for part in block for b, bar in enumerate(part.bars)
                           if any(el.tag == "print" and el.get("new-system") == "yes"
                                  for el in bar.lead)})
    if len(starts) != n:
        return None
    return [hi - lo for lo, hi in zip(starts, starts[1:] + [total])]


def _by_staves(sections, lay, spec, lead=False, trail=False):
    """The sections of a page regrouped after the job's "staves" for that page (a list
    of systems, each the part of every staff top to bottom, None for a staff that is
    no part). lead, trail: systems of another piece stand above or below the told ones
    and are left out. Returns [(parts read, their part numbers, unclear, told
    systems, bars of every staff read)], one entry per file or per run of files that
    make up one told system, or None where the staffs the reader found do not add up
    to the told ones."""
    if lay is None or len(lay.sections) != len(sections):
        return None
    blocks = [_flatten(block) for block, _unclear in sections]
    flat = []                     # per system of the page: (section, staffs in it)
    for i, sec in enumerate(lay.sections):
        for si in sec["systems"]:
            n = len(lay.systems[si]["staffs"])
            if n > len(blocks[i]):
                return None
            flat.append((i, n))         # n smaller: a one-staff system in a file of two-staff ones

    def runs_from(k):
        runs = []
        for t, told in enumerate(spec):
            members, total = [], 0
            while k < len(flat) and total < len(told):
                members.append(k)
                total += flat[k][1]
                k += 1
            if total != len(told):
                return None
            runs.append((members, t))
        return runs if trail or k == len(flat) else None
    runs = None
    for k0 in range(len(flat) if lead else 1):
        runs = runs_from(k0)
        if runs is not None:
            break
    if runs is None:
        return None
    systems_of = Counter(i for i, _n in flat)
    whole = {}                    # section -> told systems, where each of its systems is one
    for members, t in runs:
        if len(members) == 1:
            whole.setdefault(flat[members[0]][0], []).append(t)
    whole = {i: ts for i, ts in whole.items()
             if len(ts) == systems_of[i] and all(spec[t] == spec[ts[0]] for t in ts)
             and all(n == len(blocks[i]) for j, n in flat if j == i)}

    def cut(k):
        """The staffs of one system out of a file that holds several, by the barlines."""
        i = flat[k][0]
        mine = [j for j in range(len(flat)) if flat[j][0] == i]
        if len(mine) == 1:
            return blocks[i] if flat[k][1] == len(blocks[i]) else None
        counts = [lay.bars_in(lay.sections[i]["systems"][n]) for n in range(len(mine))]
        if any(len(part.bars) != sum(counts) for part in blocks[i]):
            counts = _marked_systems(blocks[i], len(mine))     # a barline too many or too few
            if counts is None:
                return None
        lo = sum(counts[:mine.index(k)])
        hi, n = lo + counts[mine.index(k)], flat[k][1]
        # a system of fewer staffs than the file has parts (a solo line above a choir
        # setting, the piano alone in a vocal score): it is the n neighbouring parts
        # that have its notes; all others must be empty there
        sounding = [any(e.note and e.midi is not None for bar in part.bars[lo:hi] for e in bar.evs)
                    for part in blocks[i]]
        first = [a for a in range(len(sounding) - n + 1)
                 if not any(sounding[:a]) and not any(sounding[a + n:])]
        if not first:
            return None
        top = max(first, key=lambda a: (sum(sounding[a:a + n]), -a))
        cut_parts = []
        for part in blocks[i][top:top + n]:
            bars = part.bars[lo:hi]
            if lo and bars:
                _carry_state(part, lo, bars[0])
            cut_parts.append(Part(bars))
        return cut_parts
    groups, done = [], set()
    for members, t in runs:
        i = flat[members[0]][0]
        if len(members) == 1 and i in whole:
            if i in done:
                continue
            done.add(i)
            block, systems, unclear = blocks[i], whole[i], sections[i][1]
        else:
            pieces = [cut(k) for k in members]
            if any(piece is None for piece in pieces):
                return None
            block = [part for piece in pieces for part in piece]
            systems, unclear = [t], sum(sections[j][1] for j in {flat[k][0] for k in members})
        keep = [(part, slot) for part, slot in zip(block, spec[t]) if slot is not None]
        groups.append(([part for part, _s in keep], [slot for _p, slot in keep], unclear, systems,
                       [len(part.bars) for part in block]))
    return groups


def _told_page(parts, rows, flags, sections, lay, take_no, page_no, nparts, div, spec, bars_told):
    """Add the bars of a page whose staffs the job names ("staves") to the parts."""
    if not parts:
        parts.extend(Part([]) for _ in range(nparts))
    if not isinstance(bars_told, list):
        bars_told = None
    lead = trail = False
    if isinstance(spec, list):               # "skip": systems of another piece on this page
        lead, trail = spec[:1] == ["skip"], len(spec) > 1 and spec[-1:] == ["skip"]
        spec = spec[lead:len(spec) - trail]
    groups = _by_staves(sections, lay, spec, lead, trail) if _spec_ok(spec, len(parts)) else None
    read = groups is not None
    if not read:
        found = [len(s["staffs"]) for s in lay.systems] if lay else []
        named = [len(x) if isinstance(x, list) else x for x in spec] if isinstance(spec, list) else spec
        flags.append({"code": "layout.staves_not_as_told", "page": page_no,
                      "detail": f"the job names systems of {named} staffs on this page, the reader "
                                f"found {found}; the page was not used"})
        groups = [([], [], 0, list(range(len(spec))) if isinstance(spec, list) else [], [])]
    first = True
    for block, slots, unclear, systems, counts in groups:
        if unclear:
            flags.append({"code": "asm.voices_unclear", "page": page_no, "count": unclear,
                          "detail": "chords of three or more notes on a two-voice staff"})
        done = len(parts[0].bars)
        want = sum(bars_told[t] for t in systems) if bars_told and all(
            t < len(bars_told) and isinstance(bars_told[t], int) for t in systems) else None
        nbars = want or (_mode(counts) if counts else 0)
        if not want and not read:
            flags.append({"code": "layout.bars_unknown", "page": page_no,
                          "detail": "the page was not used and the job does not say how many bars "
                                    "it has (page_bars); the bar numbers after it are too low"})
        fits = [p for p in block if len(p.bars) == nbars]
        last = parts[0].bars[-1].length if parts[0].bars else 4 * div

        def length(i):
            return fits[0].bars[i].length if fits else last
        given = dict(zip(slots, block))
        for pi, part in enumerate(parts):
            bars = list(given[pi].bars) if pi in given else []
            odd = pi in given and len(bars) != nbars
            if odd:
                flags.append({"code": "layout.barcount_mismatch", "page": page_no, "part": pi + 1,
                              "detail": f"{len(bars)} bars where the system has {nbars}; "
                                        + ("cut" if len(bars) > nbars else "filled with rests")
                                        + " at the end"})
            bars = bars[:nbars] + [_rest_bar(length(i)) for i in range(len(bars), nbars)]
            for i, bar in enumerate(bars):
                if i == 0 and done and first and not any(el.tag == "print" for el in bar.lead):
                    bar.lead.insert(0, ET.Element("print", {"new-page": "yes"}))
                _drop_repeated(bar, part.state)
                system, staff, box = _bar_place(bar, getattr(bar, "lay", lay))
                rows.append({"part": pi + 1, "bar": done + i + 1, "page": page_no,
                             "take": getattr(bar, "take", take_no), "system": system,
                             "staff": staff, "bbox": box,
                             "space": _space(getattr(bar, "lay", lay), system, staff),
                             "notes": sum(1 for e in bar.evs if e.note and e.midi is not None),
                             "shared": bar.shared, "signals": _signals(bar),
                             "shown": pi in given})
                if odd or not read:
                    # these bars are in the score, but nobody read them as they stand
                    flags.append({"code": "layout.bar_misplaced" if odd else "layout.page_not_read",
                                  "page": page_no, "part": pi + 1, "bar": done + i + 1, "risk": 0.9,
                                  "detail": "the staff has another number of bars than its system; "
                                            "which bar is which is not known" if odd else
                                            "the page was not used; this bar is a placeholder"})
                part.bars.append(bar)
        first = False


def assemble(job, base="."):
    """Returns (score root element, bars report dict)."""
    layout = job.get("layout", "asis")
    told = job.get("joins") or {}
    told_staves = job.get("staves") or {}
    told_bars = job.get("page_bars") or {}
    nparts = max([len(job.get("part_names") or [])]
                 + [x + 1 for spec in told_staves.values() if isinstance(spec, list)
                    for system in spec if isinstance(system, list)
                    for x in system if isinstance(x, int) and not isinstance(x, bool)])
    flags, sources, joins, page_info, texts = [], [], [], [], []
    for page in job["pages"]:
        takes = []
        for t in page.get("takes", []):
            path = os.path.join(base, t.get("reading") or "")
            if not t.get("reading") or not os.path.exists(path):
                continue
            lay = None
            if t.get("layout") and os.path.exists(os.path.join(base, t["layout"])):
                lay = Layout(os.path.join(base, t["layout"]))
            files = [f for f in (lay.files() if lay else [path]) if os.path.exists(f)] or [path]
            takes.append((t, lay, [musicxml.load(f) for f in files]))
        if not takes:
            flags.append({"code": "engine.failed", "page": page["page"],
                          "detail": "no reading of this page; its bars are missing"})
            continue
        sources.append((page["page"], takes))
    if not sources:
        raise ValueError("no page could be read")
    roots = [r for _p, takes in sources for _t, _l, rs in takes for r in rs]
    div = math.lcm(*{int(d.text) for root in roots for d in root.iter("divisions")} or {1})
    parts, rows = [], []
    carriers = []                                # (page, take number, layout) of the take used
    for page_no, takes in sources:
        # every take of the page as sections of parts; the carrier is the take the
        # reader itself doubts least, and bar by bar the other takes are held against it
        read = []
        for t, lay, page_roots in takes:
            sections = []
            for root in page_roots:
                block = _read_parts(root, div)
                unclear = 0
                if layout == "choir":
                    block = _flatten(block)
                    unclear = sum(complete_voices(part.bars)[1] for part in block)
                for part in block:
                    for bar in part.bars:
                        bar.take, bar.lay, bar.staffs = t["take"], lay, part.nstaves
                sections.append((block, unclear))
            doubt = sum(len(sig["codes"]) for block, _u in sections for part in block
                        for bar in part.bars for sig in _signals(bar))
            read.append((doubt, t["take"], t, lay, sections))
        read.sort(key=lambda r: (r[0], r[1]))
        _doubt, take_no, take, lay, sections = read[0]
        carriers.append((page_no, take_no, lay))
        if take.get("text") and os.path.exists(os.path.join(base, take["text"])):
            with open(os.path.join(base, take["text"]), encoding="utf-8") as f:
                texts.append((page_no, json.load(f)))
        _hold_takes_against(sections, read[1:], page_no, div, flags)
        if str(page_no) in told_staves:
            _told_page(parts, rows, flags, sections, lay, take_no, page_no, nparts, div,
                       told_staves[str(page_no)], told_bars.get(str(page_no)))
            continue
        for section, (block, unclear) in enumerate(sections, 1):
            if unclear:
                flags.append({"code": "asm.voices_unclear", "page": page_no, "count": unclear,
                              "detail": "chords of three or more notes on a two-voice staff"})
            page_roots = sections
            if parts and len(block) != len(parts):
                # a different number of parts: compare staff by staff
                before = parts
                block, parts = _flatten(block), _flatten(parts)
                _split_rows(rows, flags, before, parts)
            done = len(parts[0].bars) if parts else 0
            slots = list(range(len(block)))
            if not parts:
                parts = [Part([], p.name, p.nstaves) for p in block]
            elif len(block) != len(parts):
                small, large = sorted((len(block), len(parts)))
                where = "section" if len(page_roots) > 1 else "page"
                chosen = told.get(str(done + 1))
                ok = (isinstance(chosen, list) and len(chosen) == small and len(set(chosen)) == small
                      and all(isinstance(x, int) and 0 <= x < large for x in chosen))
                if not ok:
                    chosen = _slots(small, large)
                    flags.append({
                        "code": "layout.staff_count_changes", "page": page_no, "bar": done + 1,
                        "detail": f"{len(block)} staffs from here ({where} "
                                  f"{section if where == 'section' else page_no}), {len(parts)} before; "
                                  "the outer staffs were kept as the outer parts, which staff "
                                  f"continues which part is a guess (job option joins: "
                                  f'{{"{done + 1}": {chosen}}} says it)'})
                joins.append({"bar": done + 1, "page": page_no, "before": len(parts),
                              "after": len(block), "slots": chosen, "source": "job" if ok else "guess"})
                if len(block) > len(parts):
                    grown = [None] * large
                    for old, slot in zip(parts, chosen):
                        grown[slot] = old
                    for r in rows + [f for f in flags if "part" in f]:
                        r["part"] = chosen[r["part"] - 1] + 1      # they name parts by number
                    ref = parts[0].bars
                    parts = [p or Part([_rest_bar(ref[i].length) for i in range(done)]) for p in grown]
                else:
                    slots = chosen
            nbars = max(len(p.bars) for p in block)
            ref = max(block, key=lambda p: len(p.bars)).bars
            given = dict(zip(slots, block))
            for pi, part in enumerate(parts):
                bars = list(given[pi].bars) if pi in given else []
                if pi in given and len(bars) != nbars:
                    flags.append({"code": "layout.barcount_mismatch", "page": page_no, "part": pi + 1,
                                  "detail": f"{len(bars)} bars where another part has {nbars}; "
                                            "filled with rests at the end"})
                bars += [_rest_bar(ref[i].length) for i in range(len(bars), nbars)]
                for i, bar in enumerate(bars):
                    if i == 0 and done and section == 1 and not any(el.tag == "print" for el in bar.lead):
                        bar.lead.insert(0, ET.Element("print", {"new-page": "yes"}))
                    _drop_repeated(bar, part.state)
                    system, staff, box = _bar_place(bar, getattr(bar, "lay", lay))
                    rows.append({"part": pi + 1, "bar": done + i + 1, "page": page_no,
                                 "take": getattr(bar, "take", take_no), "system": system,
                                 "staff": staff, "bbox": box,
                             "space": _space(getattr(bar, "lay", lay), system, staff),
                                 "notes": sum(1 for e in bar.evs if e.note and e.midi is not None),
                                 "shared": bar.shared, "signals": _signals(bar),
                                 "shown": pi in given,
                                 **({"takes": bar.takes} if getattr(bar, "takes", None) else {})})
                    part.bars.append(bar)
    _apply_fixes(parts, rows, job.get("fixes"), div, flags)
    _reconcile_time(parts, div, flags)
    lyric_lines = _attach_lyrics(parts, rows, texts, flags)
    second = _second_reader(parts, rows, job, base, div, flags)
    header = roots[0]
    wanted = job.get("part_names") or []
    if layout == "choir" and parts and len(wanted) == 2 * len(parts):
        # a name for every voice (S, A, T, B) of a score whose staffs hold two voices each
        wanted = [f"{upper} / {lower}" for upper, lower in zip(wanted[::2], wanted[1::2])]
    names = [wanted[i] if i < len(wanted) else part.name for i, part in enumerate(parts)]
    # what the page itself says: part names left of the first system, the title on top
    printed = {}
    if texts:
        first_page, first_text = texts[0]
        for label in first_text.get("labels", []):
            for r in rows:
                if (r["page"], r["system"], r["staff"]) == (first_page, label["system"], label["staff"]):
                    printed.setdefault(r["part"] - 1, " / ".join(label["text"].split()))
        for i in range(len(parts)):
            if i >= len(wanted) and i in printed:
                names[i] = printed[i]
    title, title_source = job.get("title") or "", "job" if job.get("title") else None
    if not title and texts and texts[0][1].get("header"):
        head = max(texts[0][1]["header"], key=lambda h: (h["height"], -h["y"]))
        title, title_source = head["text"], "page"
        flags.append({"code": "text.title_unverified", "page": texts[0][0],
                      "detail": f"the title was read from the page once: '{title}'"})
    group = len(parts) > 1 and all(p.nstaves == 1 for p in parts) and \
        (layout == "choir" or any(f["code"] == "layout.staff_count_changes" for f in flags))
    total = len(parts[0].bars)
    starts = _piece_starts(parts) if job.get("split_pieces", True) else [0]
    root = _build_root(parts, names, header, title, group, 0, total)
    pieces = []
    for n, lo in enumerate(starts):
        hi = starts[n + 1] if n + 1 < len(starts) else total
        pieces.append({"piece": n + 1, "first_bar": lo + 1, "last_bar": hi})
        if n:
            flags.append({"code": "layout.new_piece", "bar": lo + 1,
                          "detail": f"a closing barline or the end of a repeat, then a new key or time: piece {n + 1} starts "
                                    f"here; it is also written on its own as piece-{n + 1}.musicxml"})
    for p in pieces:
        _check_time(parts[0].bars, p, div, flags)
    piece_roots = [] if len(pieces) == 1 else [
        _build_root(parts, names, header, None, group, p["first_bar"] - 1, p["last_bar"])
        for p in pieces]
    for r in rows:
        p = next(p for p in pieces if p["first_bar"] <= r["bar"] <= p["last_bar"])
        r["piece"], r["piece_bar"] = p["piece"], r["bar"] - p["first_bar"] + 1
    rows.sort(key=lambda r: (r["part"], r["bar"]))
    passed = {tag: sum(1 for el in root.iter(tag) if el.get("type", "start") == "start")
              for tag in ("slur", "tuplet", "ending", "wedge")}
    passed.update({tag: sum(1 for _ in root.iter(tag))
                   for tag in ("dynamics", "articulations", "fermata", "repeat", "lyric", "words")})
    for page_no, take_no, lay in carriers:
        systems = []
        for si, system in enumerate(lay.systems if lay else []):
            section = next((k + 1 for k, s in enumerate(lay.sections) if si in s["systems"]), None)
            systems.append({"staffs": len(system["staffs"]), "section": section})
        page_info.append({"page": page_no, "take": take_no, "systems": systems})
    first = {}
    for pi, part in enumerate(parts):
        for bar in part.bars[:1]:
            for el in bar.lead:
                if el.tag != "attributes":
                    continue
                for tag in ("clef", "key", "time"):
                    for child in el.findall(tag):
                        first.setdefault((pi, tag), []).append(
                            musicxml._clef(child) if tag == "clef" else
                            child.findtext("fifths") if tag == "key" else
                            f"{child.findtext('beats')}/{child.findtext('beat-type')}")
    score = {"parts": [{"id": f"P{i + 1}", "name": names[i], "staffs": part.nstaves,
                        "clefs": first.get((i, "clef"), []),
                        "key": (first.get((i, "key")) or [None])[0],
                        "time": (first.get((i, "time")) or [None])[0], "bars": len(part.bars)}
                       for i, part in enumerate(parts)],
             "pages": page_info, "joins": joins, "layout": layout, "pieces": pieces,
             "title": {"text": title, "source": title_source}, "second_reader": second,
             "part_names": [{"name": names[i], "source": "job" if i < len(wanted) else
                             "page" if i in printed else "reader"} for i in range(len(parts))],
             "header": texts[0][1].get("header", []) if texts else []}
    report = {"parts": names, "bars": rows, "flags": flags, "divisions": div, "layout": layout,
              "passed_through": {k: v for k, v in sorted(passed.items()) if v},
              "pages": [{"page": p, "take": t} for p, t, _l in carriers], "score": score,
              "manifest": _manifest(parts, rows, job, div, carry.load(base)), "piece_roots": piece_roots,
              "lyrics": lyric_lines}
    return root, report


def write_xml(root, path):
    ET.indent(root, space=" ")
    with open(path, "w", encoding="utf-8") as f:
        f.write('<?xml version="1.0" encoding="UTF-8"?>\n')
        f.write(ET.tostring(root, encoding="unicode"))
        f.write("\n")


def main(job_dir):
    with open(os.path.join(job_dir, "job.json"), encoding="utf-8") as f:
        job = json.load(f)
    root, report = assemble(job, job_dir)
    out = os.path.join(job_dir, "out")
    os.makedirs(out, exist_ok=True)
    write_xml(root, os.path.join(out, "score.musicxml"))
    score, manifest = report.pop("score"), report.pop("manifest")
    # the same score as a hand-style LilyPond file, where it can be written that way
    text, notes = lywriter.build(root, score["title"]["text"], [h["text"] for h in score["header"]],
                                 german=str(job.get("language") or "deu").startswith("deu"),
                                 starts=[p["first_bar"] - 1 for p in score["pieces"]])
    score["voices_ly"] = {"written": text is not None,
                          ("left_out" if text is not None else "why_not"): notes}
    if text is not None:
        with open(os.path.join(out, "voices.ly"), "w", encoding="utf-8") as f:
            f.write(text)
    for n, piece in enumerate(report.pop("piece_roots"), 1):
        write_xml(piece, os.path.join(out, f"piece-{n}.musicxml"))
    for name, obj in (("bars.json", report), ("score.json", score), ("manifest.json", manifest)):
        with open(os.path.join(out, name), "w", encoding="utf-8") as f:
            json.dump(obj, f, indent=1, sort_keys=True, ensure_ascii=False)
            f.write("\n")
    return 0
