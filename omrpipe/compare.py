"""Compare an engine's reading with a known transcription (the bench measure).

Notes are compared as (bar, onset in the bar, pitch), optionally with duration, the
way sheetscan/bench/evalscore.py does, but per staff and per voice line, so that a
result says where the reading is wrong and not only how much.

compare() takes a hand-made LilyPond transcription, compare_musicxml() a MusicXML file.
"""
from collections import Counter
from fractions import Fraction

from . import lytruth, musicxml, shape


def f1(truth, read):
    """(F1, matched, number in truth, number read) for two multisets."""
    a, b = Counter(truth), Counter(read)
    hit = sum((a & b).values())
    total = sum(a.values()) + sum(b.values())
    return (2 * hit / total if total else 1.0), hit, sum(a.values()), sum(b.values())


def align_bars(truth, read):
    """Needleman-Wunsch over two lists of per-bar multisets (Counter). Returns
    {index in read: index in truth}; bars without a partner are left out. One missed
    or extra barline then costs one bar instead of shifting everything after it."""
    n, m = len(truth), len(read)
    if n == m:
        return {i: i for i in range(n)}
    gap = -0.5

    def sim(i, j):
        a, b = truth[i], read[j]
        total = sum(a.values()) + sum(b.values())
        return 2 * sum((a & b).values()) / total if total else 0.5
    score = [[0.0] * (m + 1) for _ in range(n + 1)]
    for i in range(1, n + 1):
        score[i][0] = i * gap
    for j in range(1, m + 1):
        score[0][j] = j * gap
    for i in range(1, n + 1):
        for j in range(1, m + 1):
            score[i][j] = max(score[i - 1][j - 1] + sim(i - 1, j - 1),
                              score[i - 1][j] + gap, score[i][j - 1] + gap)
    out, i, j = {}, n, m
    while i > 0 and j > 0:
        if score[i][j] == score[i - 1][j - 1] + sim(i - 1, j - 1):
            out[j - 1] = i - 1
            i, j = i - 1, j - 1
        elif score[i][j] == score[i - 1][j] + gap:
            i -= 1
        else:
            j -= 1
    return out


def truth_lines(path, staves):
    """staves: [[variable of the upper voice, variable of the lower voice] or
    [variable], ...] top to bottom. Returns ([{"upper": [...], "lower": [...]}] per
    staff with (bar, onset, midi, dur) tuples of the sounding notes, bar length)."""
    voices, bar = lytruth.voices(path)
    if bar is None:
        raise ValueError(f"{path}: no \\time, cannot cut the notes into bars")
    out = []
    for names in staves:
        lines = []
        for name in names:
            if name not in voices:
                raise ValueError(f"{path}: no variable {name}; has {sorted(voices)}")
            line, tied = [], False
            for t, midi, dur, tie in voices[name]:
                if isinstance(midi, int) and not tied:
                    line.append((int(t // bar), Fraction(t % bar), midi, dur))
                tied = tie and isinstance(midi, int)
            lines.append(line)
        out.append({"upper": lines[0], "lower": lines[-1], "voices": len(names)})
    return out, bar


def compare(truth_path, staves, omr_path):
    """Returns a dict of plain values (JSON-ready) describing how well the reading
    matches: counts per staff and per voice line, and the bars that differ."""
    truth, _bar = truth_lines(truth_path, staves)
    score = musicxml.read(omr_path)
    omr_staves = [(p, s + 1) for p, n in enumerate(score.staves) for s in range(n)]
    res = {"staves_truth": len(truth), "staves_read": len(omr_staves), "staves": [],
           "lines": [], "differences": []}
    all_t, all_r, all_td, all_rd = [], [], [], []
    for k, tr in enumerate(truth):
        mine = [n for n in score.notes if k < len(omr_staves) and (n.part, n.staff) == omr_staves[k]]
        pooled_t = sorted(set(tr["upper"]) | set(tr["lower"])) if tr["voices"] == 1 \
            else tr["upper"] + tr["lower"]
        read = [(n.bar, n.onset, n.midi, n.dur) for n in musicxml.sounding(mine)]
        nb_t = 1 + max((b for b, *_ in pooled_t), default=-1)
        nb_r = 1 + max((n.bar for n in mine), default=-1)
        per_t = [Counter((o, p) for b, o, p, d in pooled_t if b == i) for i in range(nb_t)]
        per_r = [Counter((o, p) for b, o, p, d in read if b == i) for i in range(nb_r)]
        amap = align_bars(per_t, per_r)
        read = [(amap[b], o, p, d) for b, o, p, d in read if b in amap] \
            + [(-1 - b, o, p, d) for b, o, p, d in read if b not in amap]
        # the print shows a note shared by both voices once; count it once on the staff
        staff_t = sorted(set(pooled_t)) if tr["voices"] > 1 else pooled_t
        staff_r = sorted(set(read))
        s = f1([x[:3] for x in staff_t], [x[:3] for x in staff_r])
        sd = f1(staff_t, staff_r)
        res["staves"].append({"staff": k + 1, "bars_truth": nb_t, "bars_read": nb_r,
                              "noteheads_truth": s[2], "noteheads_read": s[3],
                              "right": s[1], "right_with_duration": sd[1],
                              "f1": round(s[0], 4), "f1_with_duration": round(sd[0], 4)})
        all_t += [x[:3] + (k,) for x in staff_t]
        all_r += [x[:3] + (k,) for x in staff_r]
        all_td += [x + (k,) for x in staff_t]
        all_rd += [x + (k,) for x in staff_r]
        for b in sorted({x[0] for x in staff_t} | {x[0] for x in staff_r}):
            a = Counter(x for x in staff_t if x[0] == b)
            c = Counter(x for x in staff_r if x[0] == b)
            if a != c:
                res["differences"].append({
                    "staff": k + 1, "bar": b + 1 if b >= 0 else None,
                    "missing": sorted(musicxml.fmt(*x[1:]) for x in (a - c).elements()),
                    "extra": sorted(musicxml.fmt(*x[1:]) for x in (c - a).elements())})
        if tr["voices"] > 1:
            up, lo, extra = shape.two_lines(mine)
            for name, line, t in (("upper", up, tr["upper"]), ("lower", lo, tr["lower"])):
                got = [(amap.get(e.bar, -1 - e.bar), e.onset, e.midi, e.dur)
                       for e in line if e.midi is not None]
                r = f1(t, got)
                bad = sorted({x[0] + 1 for x in (Counter(t) - Counter(got)).elements()}
                             | {x[0] + 1 for x in (Counter(got) - Counter(t)).elements() if x[0] >= 0})
                res["lines"].append({"staff": k + 1, "line": name, "notes_truth": r[2],
                                     "notes_read": r[3], "right": r[1],
                                     "f1": round(r[0], 4), "bars_differing": bad,
                                     "extra_voice_notes": extra})
    p, pd = f1(all_t, all_r), f1(all_td, all_rd)
    res["noteheads_truth"], res["noteheads_read"] = p[2], p[3]
    res["right"], res["right_with_duration"] = p[1], pd[1]
    res["f1"], res["f1_with_duration"] = round(p[0], 4), round(pd[0], 4)
    if res["lines"]:
        res["line_notes_truth"] = sum(x["notes_truth"] for x in res["lines"])
        res["line_notes_right"] = sum(x["right"] for x in res["lines"])
    return res


def flat_staves(score):
    """[(part index, staff in the part)] top to bottom: the staves of all parts in file
    order, so that it does not matter how a file groups its staves into parts."""
    return [(p, s + 1) for p, n in enumerate(score.staves) for s in range(n)]


def _per_bar(notes, nbars):
    return [Counter((o, p) for b, o, p, d in notes if b == i) for i in range(nbars)]


def _aligned(staff_t, nb_t, read, nb_r, shift=0):
    """The read notes with their bar numbers replaced by the truth's (bars without a
    partner get -1 - their own number), each notehead once."""
    read = [(b, o, p + shift, d) for b, o, p, d in read]
    amap = align_bars(_per_bar(staff_t, nb_t), _per_bar(read, nb_r))
    return sorted({(amap[b], o, p, d) if b in amap else (-1 - b, o, p, d) for b, o, p, d in read})


def compare_musicxml(truth_path, omr_path, staves=None):
    """compare() for a truth that is a MusicXML file. Staff k of the truth is compared
    with staff k of the reading, both counted top to bottom across parts (an engine may
    put two staves into one part where the truth has two parts, or the other way round).

    staves: for a page that prints more staves than the truth holds (a full score whose
    truth is the choir), the 1-based numbers of the printed staves the truth staves
    stand for; the other staves of the reading are left out. Default: all, in order.

    A note is (bar, onset in the bar, pitch) and, for the second count, its duration;
    of a tied note only the start counts; a notehead that two voices of a staff share
    counts once. One wrong duration moves every later onset of its voice in that bar, so
    "right_pitch" also counts the notes whose pitch is in the right bar at any place.
    A staff that only one side has is reported once ("only_in"), with its notes counted
    as missing or extra, but not bar by bar; "staves_fit" is false then, and the note
    counts say little, because staff k of the reading need not be staff k of the page.
    Where at least half of a staff is right an octave higher or lower and less as read
    (a clef read without its 8), "octave" says so; the counts stay those of the pitches
    as read."""
    truth, score = musicxml.read(truth_path), musicxml.read(omr_path)
    t_staves, r_staves = flat_staves(truth), flat_staves(score)
    if staves is None:
        pairs = [(k, k) for k in range(max(len(t_staves), len(r_staves)))]
    else:
        if len(staves) != len(t_staves):
            raise ValueError(f"{truth_path}: {len(t_staves)} staves, but {len(staves)} are named")
        pairs = [(k, j - 1) for k, j in enumerate(staves)]

    def notes_of(sc, where, idx):
        if not 0 <= idx < len(where):
            return None, 0
        mine = [n for n in sc.notes if (n.part, n.staff) == where[idx]]
        return ([(n.bar, n.onset, n.midi, n.dur) for n in musicxml.sounding(mine)],
                sc.bars[where[idx][0]])
    res = {"staves_truth": len(t_staves), "staves_read": len(r_staves), "staves": [],
           "differences": []}
    if staves is not None:
        res["staves_compared"] = list(staves)
    all_t, all_r, all_td, all_rd = [], [], [], []
    for k, j in pairs:
        (tn, nb_t), (rn, nb_r) = notes_of(truth, t_staves, k), notes_of(score, r_staves, j)
        staff_t = sorted(set(tn or []))
        staff_r = _aligned(staff_t, nb_t, rn or [], nb_r)
        s = f1([x[:3] for x in staff_t], [x[:3] for x in staff_r])
        sd = f1(staff_t, staff_r)
        by_pitch = f1([(x[0], x[2]) for x in staff_t], [(x[0], x[2]) for x in staff_r])[1]
        entry = {"staff": k + 1, "bars_truth": nb_t, "bars_read": nb_r,
                 "noteheads_truth": s[2], "noteheads_read": s[3],
                 "right": s[1], "right_with_duration": sd[1], "right_pitch": by_pitch,
                 "f1": round(s[0], 4), "f1_with_duration": round(sd[0], 4)}
        if staves is not None:
            entry["staff_read"] = j + 1
        all_t += [x[:3] + (k,) for x in staff_t]
        all_r += [x[:3] + (k,) for x in staff_r]
        all_td += [x + (k,) for x in staff_t]
        all_rd += [x + (k,) for x in staff_r]
        res["staves"].append(entry)
        if tn is None or rn is None:
            entry["only_in"] = "reading" if tn is None else "truth"
            continue
        for shift in (-12, 12):
            hit = f1([x[:3] for x in staff_t],
                     [x[:3] for x in _aligned(staff_t, nb_t, rn, nb_r, shift)])[1]
            if hit > max(s[1], entry.get("octave", {}).get("right", 0)) and 2 * hit >= s[2]:
                entry["octave"] = {"shift": shift, "right": hit}
        for b in sorted({x[0] for x in staff_t} | {x[0] for x in staff_r}):
            a = Counter(x for x in staff_t if x[0] == b)
            c = Counter(x for x in staff_r if x[0] == b)
            if a != c:
                res["differences"].append({
                    "staff": k + 1, "bar": b + 1 if b >= 0 else None,
                    "missing": sorted(musicxml.fmt(*x[1:]) for x in (a - c).elements()),
                    "extra": sorted(musicxml.fmt(*x[1:]) for x in (c - a).elements())})
    p, pd = f1(all_t, all_r), f1(all_td, all_rd)
    res["noteheads_truth"], res["noteheads_read"] = p[2], p[3]
    res["right"], res["right_with_duration"] = p[1], pd[1]
    res["right_pitch"] = sum(x["right_pitch"] for x in res["staves"])
    res["staves_fit"] = not any("only_in" in x for x in res["staves"])
    res["f1"], res["f1_with_duration"] = round(p[0], 4), round(pd[0], 4)
    return res


def describe(omr_path):
    """What an engine found in a file, without any truth: for expectations."""
    score = musicxml.read(omr_path)
    first = {}
    for a in score.attrs:
        first.setdefault((a.part, a.kind, a.staff), a.value)
    return {
        "parts": len(score.bars),
        "staves": sum(score.staves),
        "staves_per_part": score.staves,
        "bars": score.bars,
        "systems": [len(s) for s in score.systems],
        "key": sorted({v for (p, k, s), v in first.items() if k == "key"}),
        "time": sorted({v for (p, k, s), v in first.items() if k == "time"}),
        "clefs": [first.get((p, "clef", s + 1), "?")
                  for p, n in enumerate(score.staves) for s in range(n)],
        "clef_changes": sum(1 for a in score.attrs if a.kind == "clef") - sum(score.staves),
        "pitched_notes": len(musicxml.sounding(score.notes)),
        "unusual_barlines": sorted({(a.bar + 1, a.value) for a in score.attrs
                                    if a.kind == "barline" and a.bar + 1 < max(score.bars)}),
        "notes_without_position": sum(1 for n in score.notes if n.pos is None and not n.whole_bar),
        "part_names": score.names,
    }
