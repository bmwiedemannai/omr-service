"""risk: how likely the reading of a bar is wrong.

usage: omrpipe risk fit --out MODEL.json ROWS.json ...     fit the model on labelled bars
       omrpipe risk test ROWS.json ...                     leave one source out, each in turn
       omrpipe risk show [MODEL.json]                      the weights and base rates

One model for every source. A sign of doubt (of the reader about its own notes, of the
detector that compared the reading with the page, of the bar's length) has a weight
that is the same everywhere: how much more often it shows on a wrong bar than on a
right one. What differs from source to source is the base rate, the share of wrong
bars among the bars without any sign; an engraved vocal score and a hand-copied full
score are far apart there. So the weights are fitted over all sources that have a
truth, with one base rate per source, and a new source needs one number only.

Why not one probability per sign (as the BWV 248 checker has them): "the detector
reads another rhythm" is wrong in 0 % of the bars of a born-digital score, 4 % of an
engraved vocal score and 55 % of a hand-copied one. The sign is the same, the source
is not.

A source without a truth gets the default base rate (the median of the known ones);
the order of its bars does not depend on it, only the numbers do. The review summary
says which was used.

Rows (what `omrpipe work rows` and partitur's risk_rows.py write): a list of
{"source": NAME, "right": 0 or 1, "notes": notes in the truth, "features": {name: value}}.
Everything here is plain Python and gives the same bytes on every run.
"""
import json
import math
import os
import sys
from fractions import Fraction

MODEL = os.path.join(os.path.dirname(os.path.abspath(__file__)), "risk_model.json")
# a packaged model by name (job.json "risk_model": "variants" = the variant stage's
# re-scoring model, risk_model.variants.json); any other value is a path
PACKAGED = {"variants": os.path.join(os.path.dirname(MODEL), "risk_model.variants.json")}
MARK_RISK = 0.1          # from this risk on a bar is marked for review
P_FLOOR = 0.001          # a reader's probability below this counts as this
L2 = 1.0                 # ridge on the weights
SOURCE_POWER = 0.5       # a source of n bars weighs n ** this: between "every bar the same" (1)
                         # and "every source the same" (0). With 12 sources left out in turn,
                         # 0 / 0.5 / 1 and ridge 1 / 10 all find 45-50 % of the wrong bars in
                         # the first 10 % (no real difference). Ridge 10 shrinks rare, exact
                         # signs (bar.fill: 12 wrong bars, no right one) to almost nothing.
_cache = {}


def load(path=None):
    """The model, or None where there is none (then nothing is calibrated)."""
    path = PACKAGED.get(path, path) or MODEL
    if path not in _cache:
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                _cache[path] = json.load(f)
        else:
            _cache[path] = None
    return _cache[path]


def load_reader(out_dir):
    """The map reader's word per bar of the score (out/reader.json, written by
    `omrpipe reader`): {(part, bar): {"agrees", "fill_ok", "conf", "reading"}}, 1-based
    like the rows of bars.json. A part with several staffs agrees only where every
    staff the reader read agrees. {} when the reader did not run."""
    path = os.path.join(out_dir, "reader.json")
    if not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    out = {}
    for key, value in sorted(data.get("bars", {}).items()):
        part, _staff, bar = key.split("/")
        k = (int(part[1:]), int(bar[1:]))
        value = dict(value)
        if "confirm" in value:
            # a confirmed reading (two readers, e11c_jobread --confirm) or the vote
            # (e11c_jobread --vote, 21 Dec 2026): "agrees" is the confirmed word / the vote's
            # decision; the risk signs take the second reader's (v4's) own word, the sign the
            # shipped risk model was fitted on (16 Dec 2026: the confirmed word as the sign left
            # 13 vs 6 wrong Ricordi bars unmarked; 21 Dec 2026: refitted on v4's word from the
            # vote read, the vote's decision as a sign left more hand-copy bars unmarked)
            value["risk"] = None if value["confirm"] is None else \
                {"agrees": bool(value["confirm"]), "fill_ok": value.get("confirm_fill_ok")}
        mine = out.get(k)
        if mine is None:
            out[k] = value
        else:
            mine["agrees"] = mine["agrees"] and value["agrees"]
            mine["fill_ok"] = mine["fill_ok"] and value["fill_ok"]
            mine["conf"] = min(mine["conf"], value["conf"])
            mine["reading"] += " | " + value["reading"]
            if "risk" in mine or "risk" in value:
                a, b = mine.get("risk"), value.get("risk")
                mine["risk"] = None if a is None or b is None else \
                    {"agrees": a["agrees"] and b["agrees"],
                     "fill_ok": None if a["fill_ok"] is None or b["fill_ok"] is None
                     else a["fill_ok"] and b["fill_ok"]}
    return out


def risk_word(reader):
    """The reader entry the risk signs use: the second reader's own word where the
    reading was confirmed (load_reader's "risk"; None: no sign), else the entry."""
    if reader and "risk" in reader:
        return reader["risk"]
    return reader


def upbeat_word(reader):
    """load_reader's entry of a bar that is an upbeat (pickups()): that its own reading does
    not fill the metre is no sign there, and the vote's veto for it (why "fill_bad": the
    readers agree with the reading) is lifted."""
    out = dict(reader, fill_ok=True)
    if out.get("why") == "fill_bad":
        out["agrees"] = True
        del out["why"]
    if out.get("risk"):
        out["risk"] = dict(out["risk"], fill_ok=True)
    return out


def load_variants(out_dir):
    """The variant stage's words per bar (out/variants.json, omrpipe/variants.py):
    {(part, bar): {"homr": [words, differing], "reader": [words, differing], "fill_bad": n}},
    summed over the staffs of a part; fill_bad: the differing reader words that say only
    "does not fill the metre" (upbeat_variants). {} when the stage did not run."""
    path = os.path.join(out_dir, "variants.json")
    if not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    out = {}
    for key, value in sorted(data.get("bars", {}).items()):
        part, _staff, bar = key.split("/")
        k = (int(part[1:]), int(bar[1:]))
        mine = out.setdefault(k, {"homr": [0, 0], "reader": [0, 0], "fill_bad": 0})
        for kind in ("homr", "reader"):
            for i in (0, 1):
                mine[kind][i] += value.get(kind, [0, 0])[i]
        mine["fill_bad"] += value.get("fill_bad", 0)
    return out


def upbeat_variants(v):
    """load_variants' entry of a bar that is an upbeat (pickups()): a reader variant that left
    the bar open only because it does not fill the metre agrees with the reading, as the
    vote of the first reading does there (upbeat_word)."""
    n, d = v["reader"]
    return dict(v, reader=[n, max(0, d - v.get("fill_bad", 0))])


def variant_features(v):
    """Signs of the variant stage (R4TH): hvx.one / hvx.two = one / two or more of the homr
    variants read the bar otherwise; rvx.agrees / rvx.differs = share of the reader variants
    that agree / differ with the reading. Nothing where the stage gave no word."""
    f = {}
    if not v:
        return f
    nd = v.get("homr", [0, 0])[1]
    if nd == 1:
        f["hvx.one"] = 1.0
    elif nd >= 2:
        f["hvx.two"] = 1.0
    n, d = v.get("reader", [0, 0])
    if n:
        if d:
            f["rvx.differs"] = round(d / n, 4)
        if n - d:
            f["rvx.agrees"] = round((n - d) / n, 4)
    return f


def edges(score, starts=None):
    """(first bars, last bars) of the pieces in the score, 0-based: starts are the bars a
    piece starts with (assemble's pieces; default: the score is one piece)."""
    first = sorted(set(starts or ()) | {0})
    last = {b - 1 for b in first if b} | {max(score.bars, default=1) - 1}
    return set(first), last


def pickups(score, starts=None):
    """{(part, bar)}: the bars that are short for a reason: the first bar of a piece where
    no voice fills the metre (an upbeat), and the last bar of a piece that is short by what
    its upbeat has. Of such a bar "does not fill the metre" says nothing."""
    first, last = edges(score, starts)
    total = {}
    for n in score.notes:
        if n.grace or n.chord or n.whole_bar:
            continue
        key = (n.part, n.bar, n.staff, n.voice)
        total[key] = total.get(key, Fraction(0)) + n.dur
    longest = {}
    for (part, bar, _staff, _voice), length in total.items():
        longest[(part, bar)] = max(longest.get((part, bar), Fraction(0)), length)
    out = set()
    for (part, bar), length in sorted(longest.items()):
        want = _metre(_at(score.attrs, "time", part, bar))
        if want is None or not 0 < length < want:
            continue
        if bar in first:
            out.add((part, bar))
        elif bar in last:
            up = longest.get((part, max(b for b in first if b <= bar)), Fraction(0))
            if 0 < up < want and up + length == want:
                out.add((part, bar))
    return out


def bar_fill(score, starts=None):
    """{(part, bar): True} for the bars in which a voice does not fill the metre.
    Not said of the first and the last bar of a piece (upbeat and its complement; starts:
    the bars a piece starts with, default the score is one piece) and of a voice that
    rests the whole bar."""
    first, last = edges(score, starts)
    metre, at = {}, {}
    for a in score.attrs:
        if a.kind == "time" and "/" in a.value:
            try:
                beats, unit = (int(x) for x in a.value.split("/"))
            except ValueError:
                continue
            at.setdefault(a.part, []).append((a.bar, Fraction(beats * 4, unit)))
    total, whole = {}, set()
    for n in score.notes:
        if n.grace or n.chord:
            continue
        key = (n.part, n.bar, n.voice)
        total[key] = total.get(key, Fraction(0)) + n.dur
        if n.whole_bar:
            whole.add(key)
    bad = {}
    for (part, bar, voice), length in sorted(total.items()):
        if (part, bar, voice) in whole or bar in first or bar in last or bar + 1 >= score.bars[part]:
            continue
        want = None
        for start, value in at.get(part, []):
            if start <= bar:
                want = value
        if want is not None and length != want:
            bad[(part, bar)] = True
    return bad


# ---------------------------------------------------------------- shape signs (R6b)
# Signs read off the reading alone, aimed at the wrong bars no other reader catches:
# a bar an octave away from its neighbours, a long note short by a dot or by half its
# value, a slur between two notes of one pitch (a tie read as a slur), a spelling that
# respells a note of the key (A flat in E major). Off by default: a model without
# weights for them scores every bar as before.

FIFTHS = {"F": -1, "C": 0, "G": 1, "D": 2, "A": 3, "E": 4, "B": 5}
OCTAVE_JUMP = 10         # semitones between the bar's mean pitch and both neighbours'
OCTAVE_EDGE = 7          # ... and across both bar lines, in the same direction
RANGE_JUMP = 12          # semitones between the bar's mean pitch and the staff's median


def notations(path):
    """What musicxml.Score leaves out, per (part, bar): the notes in document order as
    dicts {voice, staff, onset, dur, midi, step, alter, chord, grace, tie_start, tie_stop,
    slur_start, slur_stop, fermata}. Rests have midi None."""
    from . import musicxml
    root = musicxml.load(path)
    out = {}
    for pi, part in enumerate(root.findall("part")):
        div = 1
        for bi, meas in enumerate(part.findall("measure")):
            t = last = Fraction(0)
            mine = out.setdefault((pi, bi), [])
            for el in meas:
                if el.tag == "attributes" and el.findtext("divisions"):
                    div = int(el.findtext("divisions"))
                elif el.tag == "backup":
                    t -= Fraction(int(el.findtext("duration")), div)
                elif el.tag == "forward":
                    t += Fraction(int(el.findtext("duration")), div)
                elif el.tag == "note":
                    grace = el.find("grace") is not None
                    chord = el.find("chord") is not None
                    d = el.findtext("duration")
                    dur = Fraction(int(d), div) if d and not grace else Fraction(0)
                    pitch = el.find("pitch")
                    step = alter = midi = None
                    if pitch is not None:
                        step = pitch.findtext("step")
                        alter = int(float(pitch.findtext("alter") or 0))
                        midi = 12 * (int(pitch.findtext("octave")) + 1) + musicxml.STEP[step] + alter
                    ties = {x.get("type") for x in el.findall("tie")}
                    slurs = {x.get("type") for x in el.iter("slur")}
                    mine.append({"voice": el.findtext("voice") or "1", "staff": int(el.findtext("staff") or 1),
                                 "onset": t - last if chord else t, "dur": dur, "midi": midi,
                                 "step": step, "alter": alter, "chord": chord, "grace": grace,
                                 "tie_start": "start" in ties, "tie_stop": "stop" in ties,
                                 "slur_start": "start" in slurs, "slur_stop": "stop" in slurs,
                                 "fermata": any(True for _ in el.iter("fermata"))})
                    if not chord and not grace:
                        last = dur
                        t += dur
    return out


def _at(attrs, kind, part, bar, staff=1):
    """The value of the last attribute of this kind in force at the bar (or None)."""
    value = None
    for a in attrs:
        if a.kind == kind and a.part == part and a.bar <= bar and a.staff in (0, staff):
            value = a.value
    return value


def _metre(value):
    try:
        beats, unit = (int(x) for x in value.split("/"))
        return Fraction(beats * 4, unit)
    except (AttributeError, ValueError):
        return None


def enharmonic_odd(step, alter, fifths):
    """The note is not in the major scale of the key, but its other spelling is
    (A flat in E major: G sharp). Common chromatic notes (F sharp in C) are not."""
    pos = FIFTHS[step] + 7 * alter

    def inside(p):
        return fifths - 1 <= p <= fifths + 5
    return not inside(pos) and (inside(pos + 12) or inside(pos - 12))


def shape_signs(score, marks=None, starts=None):
    """{(part, bar): {sign: 1.0}} from the reading itself (musicxml.Score; marks =
    notations() of the same file for the signs that need slurs, fermatas, spelling):
      pitch.octave_jump  the bar's mean pitch is OCTAVE_JUMP semitones above (below) both
                         neighbouring bars' of its staff, and so are its first and last
                         notes against the notes across the bar lines (no leap in the melody)
      pitch.range        the bar's mean pitch is RANGE_JUMP semitones from the staff's median
      fill.long_short    a voice is short of the metre by half its longest note (a dot not
                         read) or by the whole of it (a breve read as a whole); the last bar
                         too, not the first (upbeat), not when the first and last bars add
                         up to the metre
      fill.fermata_short a voice is short of the metre and its last note has a fermata
      tie.slur_same      a slur from a note to the next one of its voice on the same pitch
                         and no tie (a tie read as a slur)
      spell.enharmonic   a note spelled against the key (enharmonic_odd)
    starts: the bars a piece starts with (default: the score is one piece); what is said of
    the first and last bar holds for the first and last bar of every piece."""
    out = {}
    piece_first, piece_last = edges(score, starts)

    def put(key, name):
        out.setdefault(key, {})[name] = 1.0

    pitched = {}
    for n in score.notes:
        if n.midi is not None and not n.grace:
            pitched.setdefault((n.part, n.staff, n.bar), []).append(n)
    by_staff = {}
    for (part, staff, bar), ns in pitched.items():
        by_staff.setdefault((part, staff), []).extend(n.midi for n in ns)
    for (part, staff, bar), ns in sorted(pitched.items()):
        mean = sum(n.midi for n in ns) / len(ns)
        allm = sorted(by_staff[(part, staff)])
        if len(allm) >= 20 and abs(mean - allm[len(allm) // 2]) >= RANGE_JUMP:
            put((part, bar), "pitch.range")
        prev, nxt = pitched.get((part, staff, bar - 1)), pitched.get((part, staff, bar + 1))
        if not prev or not nxt:
            continue
        first = min(ns, key=lambda n: (n.onset, -n.midi)).midi
        lastn = max(ns, key=lambda n: (n.onset, n.midi)).midi
        p_last = max(prev, key=lambda n: (n.onset, n.midi)).midi
        n_first = min(nxt, key=lambda n: (n.onset, -n.midi)).midi
        d = [mean - sum(n.midi for n in prev) / len(prev), mean - sum(n.midi for n in nxt) / len(nxt),
             first - p_last, lastn - n_first]
        lim = [OCTAVE_JUMP, OCTAVE_JUMP, OCTAVE_EDGE, OCTAVE_EDGE]
        if all(x >= m for x, m in zip(d, lim)) or all(-x >= m for x, m in zip(d, lim)):
            put((part, bar), "pitch.octave_jump")
    # the metre
    total, longest = {}, {}
    for n in score.notes:
        if n.grace or n.chord:
            continue
        key = (n.part, n.bar, n.staff, n.voice)
        total[key] = total.get(key, Fraction(0)) + n.dur
        if n.midi is not None:
            longest[key] = max(longest.get(key, Fraction(0)), n.dur)
    whole = {(n.part, n.bar, n.staff, n.voice) for n in score.notes if n.whole_bar}
    last_note = {}
    if marks:
        for (part, bar), ns in marks.items():
            for x in ns:
                if x["midi"] is not None and not x["grace"] and not x["chord"]:
                    last_note[(part, bar, x["staff"], x["voice"])] = x
    for key, length in sorted(total.items()):
        part, bar, staff, voice = key
        if key in whole or bar in piece_first or key not in longest:
            continue
        want = _metre(_at(score.attrs, "time", part, bar, staff))
        if want is None or length >= want:
            continue
        if bar + 1 >= score.bars[part] or bar in piece_last:   # the last bar: the complement of an upbeat?
            start = max(b for b in piece_first if b <= bar)
            up = max((v for k, v in total.items() if k[:3] == (part, start, staff) and k in longest),
                     default=Fraction(0))          # a first bar of rests is no upbeat
            first = _metre(_at(score.attrs, "time", part, start, staff))
            if first == want and 0 < up < want and up + length == want:
                continue
        deficit, big = want - length, longest[key]
        if big >= 2 and deficit in (big / 2, big):     # a half note or longer
            put((part, bar), "fill.long_short")
        x = last_note.get(key)
        if x and x["fermata"]:
            put((part, bar), "fill.fermata_short")
    if not marks:
        return out
    # slurs on one pitch, spelling against the key
    seq = {}
    for (part, bar), ns in sorted(marks.items()):
        for x in ns:
            if x["midi"] is None or x["grace"]:
                continue
            if x["step"] is not None:
                fifths = _at(score.attrs, "key", part, bar, x["staff"])
                try:
                    k = int(fifths) if fifths is not None else None
                except ValueError:
                    k = None
                if k is not None and enharmonic_odd(x["step"], x["alter"], k):
                    put((part, bar), "spell.enharmonic")
            if not x["chord"]:
                seq.setdefault((part, x["staff"], x["voice"]), []).append((bar, x))
    for (part, _staff, _voice), ns in sorted(seq.items()):
        for (bar, a), (bar2, b) in zip(ns, ns[1:]):
            if a["slur_start"] and not a["tie_start"] and not b["tie_stop"] and a["midi"] == b["midi"] \
                    and (b["slur_stop"] or bar2 == bar + 1):
                put((part, bar), "tie.slur_same")
    return out


def features(notes, verdicts, fill_bad, row=None):
    """What is known about one bar of one reading.
    notes: the reading's notes of the bar that sound (musicxml.Note with .check);
    verdicts: the checker's entries for the bar (check.json), [] if none;
    fill_bad: bar_fill says so; row: the bar's entry in bars.json (second reader,
    takes, what assemble did to the bar, and "reader": {"agrees", "fill_ok", "conf"}
    from the map reader where it ran; without it the reader signs are absent, not
    "agrees").
    Not seen at all: a bar read as empty that has notes on the page (the checker does
    not look for heads where the reading has none)."""
    f = {}
    if not notes:
        f["bar.empty"] = 1.0
    checks = [n.check or {} for n in notes]
    pp = [float(c["pp"]) for c in checks if "pp" in c]
    pr = [float(c["pr"]) for c in checks if "pr" in c]
    if pp:
        f["homr.pp"] = round(-math.log(max(min(pp), P_FLOOR)), 4)
        f["homr.pp_n"] = float(min(sum(x < 0.8 for x in pp), 3))
    if pr:
        f["homr.pr"] = round(-math.log(max(min(pr), P_FLOOR)), 4)
    head = sum(c.get("head") in ("shared", "none") for c in checks)
    off = sum(c.get("off", "0") not in ("0", "-0") for c in checks)
    if head:
        f["homr.head"] = float(min(head, 2))
    if off:
        f["homr.off"] = float(min(off, 3))
    if fill_bad and notes:               # of a bar of rests it says nothing about notes
        f["bar.fill"] = 1.0
    if any("tuplet" in c for c in checks):
        f["homr.tuplet"] = 1.0
    row = row or {}
    second = row.get("second") if (row.get("second") or {}).get("used") else None
    if second:
        f["second.agrees" if second["agrees"] else "second.differs"] = 1.0
    if row.get("takes"):
        f["takes.differ"] = 1.0
    if row.get("system_disputed"):
        f["layout.disputed"] = 1.0
    if row.get("shared"):
        f["asm.shared"] = 1.0
    f.update(variant_features(row.get("variants")))   # the variant stage, where it ran
    f.update(row.get("shape") or {})   # shape_signs (R6b), where the caller computed them
    f.update(row.get("ink") or {})     # the pixel ledger (E11d, ledger_ink.load_ink), where it ran
    reader = risk_word(row.get("reader"))   # the map reader (E11c) on the same staff, if it ran
    if reader:
        f["reader.agrees" if reader.get("agrees") else "reader.differs"] = 1.0
        if reader.get("fill_ok") is False:   # its own reading does not fill the metre
            f["reader.fill_bad"] = 1.0
    for v in verdicts:
        for flag in v.get("flags", []):
            f["det." + flag] = 1.0
        for x in v.get("review", []):
            f["det.why." + (x["reason"] if isinstance(x, dict) else x)] = 1.0
    return {k: v for k, v in f.items() if v}


def informed(notes, verdicts, row=None):
    """Is there anything to judge the bar by: the reader's own check of a note, a
    verdict of the checker, a second reader or a second take. Without any of them the
    bar is unverified, not safe."""
    row = row or {}
    return any(n.check for n in notes) or any(v.get("checked") for v in verdicts) \
        or bool((row.get("second") or {}).get("used")) or bool(row.get("takes")) \
        or bool(row.get("reader"))


def logit(feats, model):
    return sum(model["weights"].get(k, 0.0) * v for k, v in feats.items())


def base(model, source=None, estimate=None):
    """The intercept of a source: fitted where the source has a truth, else the estimate
    from the map reader (reader_base) where there is one, else the median of the fitted
    sources."""
    known = model["sources"].get(source) if source else None
    if known:
        return known["base"], "fitted on this source"
    if estimate is not None:
        return estimate, "estimated from where the map reader disagrees"
    return model["default_base"], "assumed (median of the sources with a truth)"


def risk(feats, model, source=None, estimate=None):
    z = logit(feats, model) + base(model, source, estimate)[0]
    return round(1 / (1 + math.exp(-max(-30.0, min(30.0, z)))), 4)


READER_GUARD = 0.10      # the reader's own bar-length errors above this: no estimate
READER_MIN_BARS = 50


def reader_base(scored, guard=READER_GUARD, min_bars=READER_MIN_BARS):
    """The base rate of a source without a truth, from the map reader: scored is
    [(logit without intercept, reader entry or None)] for the source's bars with notes.
    The share of wrong bars is taken to be the share of bars where the reader differs
    from the reading and its own bar fills the metre (a disagreement where it does not
    is mostly the reader's error). Measured 30 Nov 2026 with each source's truth: within
    about a point on the BWV 248 editions and the Ricordi vocal score, but 3x too high on
    phone photos and half too low on a hand-copied score, where the reader's own
    bar-length errors are 30 and 60 % (BWV 1-5 %). So no estimate when more than `guard`
    of the reader's bars do not fill the metre, or with fewer than `min_bars` bars.
    Returns the intercept that makes the model's expected number of wrong bars equal
    to that share, or None."""
    mine = [(z, risk_word(x)) for z, x in scored if risk_word(x)]
    if len(mine) < min_bars:
        return None
    if sum(1 for _z, x in mine if x.get("fill_ok") is False) > guard * len(mine):
        return None
    target = sum(1 for _z, x in mine if not x["agrees"] and x.get("fill_ok") is not False)
    lo, hi = -30.0, 30.0
    for _ in range(100):
        mid = (lo + hi) / 2
        if sum(1 / (1 + math.exp(-max(-30.0, min(30.0, z + mid)))) for z, _x in mine) > target:
            hi = mid
        else:
            lo = mid
    return round((lo + hi) / 2, 4)


def _solve(a, b):
    """Gaussian elimination with partial pivoting; a is n x n, b has n entries."""
    n = len(b)
    m = [row[:] + [b[i]] for i, row in enumerate(a)]
    for c in range(n):
        p = max(range(c, n), key=lambda r: abs(m[r][c]))
        m[c], m[p] = m[p], m[c]
        for r in range(c + 1, n):
            k = m[r][c] / m[c][c]
            if k:
                for j in range(c, n + 1):
                    m[r][j] -= k * m[c][j]
    x = [0.0] * n
    for c in range(n - 1, -1, -1):
        x[c] = (m[c][n] - sum(m[c][j] * x[j] for j in range(c + 1, n))) / m[c][c]
    return x


def fit(rows, l2=L2):
    """Logistic regression: one weight per feature, one intercept per source. A source
    of n bars weighs n ** SOURCE_POWER."""
    names = sorted({k for r in rows for k in r["features"]})
    sources = sorted({r["source"] for r in rows})
    col = {k: i for i, k in enumerate(names)}
    scol = {s: len(names) + i for i, s in enumerate(sources)}
    n = len(names) + len(sources)
    count = {s: sum(1 for r in rows if r["source"] == s) for s in sources}
    total = sum(count[s] ** SOURCE_POWER for s in sources)
    data = []
    for r in rows:
        x = sorted([(col[k], float(v)) for k, v in r["features"].items()] + [(scol[r["source"]], 1.0)])
        data.append((x, 1.0 - r["right"],
                     len(rows) * count[r["source"]] ** SOURCE_POWER / (total * count[r["source"]])))
    pen = [l2] * len(names) + [l2 * 1e-3] * len(sources)
    w = [0.0] * n
    for _ in range(100):
        g = [pen[i] * w[i] for i in range(n)]
        h = [[0.0] * n for _ in range(n)]
        for i in range(n):
            h[i][i] = pen[i] + 1e-9
        for x, y, weight in data:
            z = max(-30.0, min(30.0, sum(w[i] * v for i, v in x)))
            p = 1 / (1 + math.exp(-z))
            for i, v in x:
                g[i] += weight * (p - y) * v
                k = weight * p * (1 - p) * v
                for j, u in x:
                    h[i][j] += k * u
        step = _solve(h, g)
        w = [w[i] - step[i] for i in range(n)]
        if max(abs(s) for s in step) < 1e-9:
            break
    intercepts = sorted(w[scol[s]] for s in sources)
    mid = len(intercepts) // 2
    median = intercepts[mid] if len(intercepts) % 2 else (intercepts[mid - 1] + intercepts[mid]) / 2
    return {"version": 1, "l2": l2,
            "weights": {k: round(w[col[k]], 4) for k in names},
            "default_base": round(median, 4),
            "sources": {s: {"base": round(w[scol[s]], 4), "bars": count[s],
                            "wrong": sum(1 for r in rows if r["source"] == s and not r["right"])}
                        for s in sources}}


def _auc(scored):
    """scored: [(score, wrong)]. Ties count half."""
    wrong = [s for s, y in scored if y]
    right = sorted(s for s, y in scored if not y)
    if not wrong or not right:
        return None
    import bisect
    total = 0.0
    for s in wrong:
        lo, hi = bisect.bisect_left(right, s), bisect.bisect_right(right, s)
        total += lo + (hi - lo) / 2
    return total / (len(wrong) * len(right))


def caught(scored, share):
    """The share of the wrong bars found when `share` of the right bars is marked,
    the bars taken in the order of their score (ties: in proportion)."""
    wrong = [s for s, y in scored if y]
    right = sorted((s for s, y in scored if not y), reverse=True)
    k = int(round(share * len(right)))
    if not wrong or not right:
        return None
    if k == 0:
        return 0.0
    cut = right[k - 1]
    above = sum(s > cut for s in wrong)
    tied_w, tied_r = sum(s == cut for s in wrong), sum(s == cut for s in right)
    used = k - sum(s > cut for s in right)
    return (above + tied_w * used / tied_r) / len(wrong)


def test(rows, l2=L2, out=sys.stdout):
    """Every source in turn: the weights fitted on the others, its bars put in order.
    Counted on the bars that have notes (a bar of rests is right almost always)."""
    print("source                           bars wrong   wrong bars found with 5 / 10 / 20 % of the "
          "right bars marked   AUC", file=out)
    result = {}
    for held in sorted({r["source"] for r in rows}):
        mine = [r for r in rows if r["source"] == held and r["notes"]]
        rest = [r for r in rows if r["source"] != held]
        n_wrong = sum(1 for r in mine if not r["right"])
        if not n_wrong or not rest:
            continue
        model = fit(rest, l2)
        scored = [(logit(r["features"], model), not r["right"]) for r in mine]
        got = [caught(scored, s) for s in (0.05, 0.10, 0.20)]
        result[held] = {"bars": len(mine), "wrong": n_wrong, "caught": got, "auc": _auc(scored)}
        print(f"{held:30} {len(mine):6} {n_wrong:5}   " + " / ".join(f"{100 * g:3.0f}" for g in got)
              + f" %   {_auc(scored):.2f}", file=out)
    return result


def main(a):
    if a.action == "show":
        model = load(a.files[0] if a.files else None)
        if not model:
            print("no model", file=sys.stderr)
            return 1
        for k, v in sorted(model["weights"].items(), key=lambda kv: (-kv[1], kv[0])):
            print(f"{v:+8.2f}  {k}")
        for s, v in sorted(model["sources"].items()):
            print(f"base {1 / (1 + math.exp(-v['base'])):.4f}  {s}  ({v['wrong']} wrong of {v['bars']} bars)")
        print(f"base {1 / (1 + math.exp(-model['default_base'])):.4f}  any other source")
        return 0
    rows = []
    for path in a.files:
        with open(path, encoding="utf-8") as f:
            rows += json.load(f)
    if a.action == "test":
        test(rows)
        return 0
    model = fit(rows)
    with open(a.out or MODEL, "w", encoding="utf-8") as f:
        json.dump(model, f, indent=1, sort_keys=True)
        f.write("\n")
    print(f"{a.out or MODEL}: {len(model['weights'])} weights from {len(rows)} bars of "
          f"{len(model['sources'])} sources")
    return 0
