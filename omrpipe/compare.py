"""Compare an engine's reading with a known transcription (the bench measure).

Notes are compared as (bar, onset in the bar, pitch), optionally with duration, the
way sheetscan/bench/evalscore.py does, but per staff and per voice line, so that a
result says where the reading is wrong and not only how much.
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
