"""assemble: build the score from the page readings.

usage: omrpipe assemble --job DIR

Reads DIR/job.json:
  {"title": "...", "layout": "asis" | "choir", "part_names": ["Sopran", ...],
   "pages": [{"page": 1, "takes": [{"take": 1, "image": "page/p001-t1.png",
                                    "reading": "page/p001-t1.musicxml"}]}]}
and writes DIR/out/score.musicxml and DIR/out/bars.json (one entry per part and bar:
where it came from and where it is on the page image, plus what happened on the way).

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
import xml.etree.ElementTree as ET
from fractions import Fraction

from . import VERSION, musicxml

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
                                  10 ** 6 + len(new)))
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


def _drop_repeated(bar, state):
    """Remove from the head of a bar the attributes that only repeat the current
    state (a later page starts with clef, key and time again)."""
    for el in list(bar.lead):
        if el.tag != "attributes":
            continue
        for child in list(el):
            key = (child.tag, child.get("number"))
            sig = ET.tostring(child)
            if child.tag in ("divisions", "staves", "part-symbol", "key", "time", "clef"):
                if state.get(key) == sig:
                    el.remove(child)
                else:
                    state[key] = sig
        if not len(el):
            bar.lead.remove(el)


def _rest_bar(length):
    """A bar of the given length for a part that a page does not show."""
    m = ET.Element("measure", {"number": "0"})
    n = ET.SubElement(m, "note")
    ET.SubElement(n, "rest", {"measure": "yes"})
    ET.SubElement(n, "duration").text = str(length)
    ET.SubElement(n, "voice").text = "1"
    return Bar(m)


def assemble(job, base="."):
    """Returns (score root element, bars report dict)."""
    layout = job.get("layout", "asis")
    flags, pages = [], []
    for page in job["pages"]:
        # the carrier: the first take of the page that has a reading
        take = path = None
        for t in page.get("takes", []):
            if t.get("reading") and os.path.exists(os.path.join(base, t["reading"])):
                take, path = t, os.path.join(base, t["reading"])
                break
        if not path:
            flags.append({"code": "engine.failed", "page": page["page"],
                          "detail": "no reading of this page; its bars are missing"})
            continue
        pages.append((page["page"], take["take"], musicxml.load(path)))
    if not pages:
        raise ValueError("no page could be read")
    div = math.lcm(*{int(d.text) for _p, _t, root in pages for d in root.iter("divisions")} or {1})
    header = pages[0][2]
    parts, rows, names = [], [], []          # parts: list of lists of Bars
    state = []
    for page_no, take_no, root in pages:
        page_parts = []
        declared = [p.findtext("part-name") or "" for p in root.iter("score-part")]
        for pi, part in enumerate(root.findall("part")):
            rescale(part, div)
            bars = [Bar(m) for m in part.findall("measure")]
            nstaves = max([int(s.text) for s in part.iter("staves")] + [1])
            if layout == "choir" and nstaves > 1:
                for staff_bars in split_staves(bars, nstaves):
                    page_parts.append((staff_bars, ""))
            else:
                page_parts.append((bars, declared[pi] if pi < len(declared) else ""))
        if layout == "choir":
            for bars, _name in page_parts:
                changed, unclear = complete_voices(bars)
                if unclear:
                    flags.append({"code": "asm.voices_unclear", "page": page_no, "count": unclear,
                                  "detail": "chords of three or more notes on a two-voice staff"})
        if parts and len(page_parts) != len(parts):
            flags.append({"code": "layout.part_count_changes", "page": page_no,
                          "detail": f"{len(page_parts)} parts on this page, {len(parts)} before"})
        nbars = max(len(b) for b, _n in page_parts)
        done = len(parts[0]) if parts else 0
        while len(parts) < len(page_parts):          # a part that appears only now
            parts.append([_rest_bar(parts[0][i].length) for i in range(done)] if parts else [])
            names.append(page_parts[len(parts) - 1][1])
            state.append({})
        for pi in range(len(parts)):
            bars = page_parts[pi][0] if pi < len(page_parts) else []
            if len(bars) != nbars:
                flags.append({"code": "layout.barcount_mismatch", "page": page_no, "part": pi + 1,
                              "detail": f"{len(bars)} bars, another part has {nbars}"})
                ref = page_parts[0][0]
                bars = bars + [_rest_bar(ref[i].length if i < len(ref) else div * 4)
                               for i in range(len(bars), nbars)]
            for i, bar in enumerate(bars):
                if i == 0 and done and not any(el.tag == "print" for el in bar.lead):
                    bar.lead.insert(0, ET.Element("print", {"new-page": "yes"}))
                _drop_repeated(bar, state[pi])
                rows.append({"part": pi + 1, "bar": done + i + 1, "page": page_no,
                             "take": take_no, "bbox": bar.bbox(),
                             "notes": sum(1 for e in bar.evs if e.note and e.midi is not None),
                             "shared": bar.shared})
                parts[pi].append(bar)
    wanted = job.get("part_names") or []
    names = [wanted[i] if i < len(wanted) else names[i] for i in range(len(parts))]
    root = ET.Element("score-partwise", {"version": "4.0"})
    if job.get("title"):
        ET.SubElement(ET.SubElement(root, "work"), "work-title").text = job["title"]
    enc = ET.SubElement(ET.SubElement(root, "identification"), "encoding")
    for software in sorted({s.text for s in header.iter("software") if s.text}):
        ET.SubElement(enc, "software").text = software
    ET.SubElement(enc, "software").text = f"omr-service {VERSION}"
    if header.find("defaults") is not None:
        root.append(header.find("defaults"))
    plist = ET.SubElement(root, "part-list")
    group = layout == "choir" and len(parts) > 1
    if group:
        g = ET.SubElement(plist, "part-group", {"type": "start", "number": "1"})
        ET.SubElement(g, "group-symbol").text = "bracket"
        ET.SubElement(g, "group-barline").text = "yes"
    for i, name in enumerate(names):
        ET.SubElement(ET.SubElement(plist, "score-part", {"id": f"P{i + 1}"}), "part-name").text = name
    if group:
        ET.SubElement(plist, "part-group", {"type": "stop", "number": "1"})
    for i, bars in enumerate(parts):
        part = ET.SubElement(root, "part", {"id": f"P{i + 1}"})
        for k, bar in enumerate(bars):
            part.append(bar.element(k + 1))
    rows.sort(key=lambda r: (r["part"], r["bar"]))
    passed = {tag: sum(1 for el in root.iter(tag) if el.get("type", "start") == "start")
              for tag in ("slur", "tuplet", "ending", "wedge")}
    passed.update({tag: sum(1 for _ in root.iter(tag))
                   for tag in ("dynamics", "articulations", "fermata", "repeat", "lyric", "words")})
    report = {"parts": names, "bars": rows, "flags": flags, "divisions": div, "layout": layout,
              "passed_through": {k: v for k, v in sorted(passed.items()) if v},
              "pages": [{"page": p, "take": t} for p, t, _r in pages]}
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
    with open(os.path.join(out, "bars.json"), "w", encoding="utf-8") as f:
        json.dump(report, f, indent=1, sort_keys=True, ensure_ascii=False)
        f.write("\n")
    return 0
