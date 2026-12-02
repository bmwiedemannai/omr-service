"""editions: one reading of a work taken bar by bar from two editions (N1).

usage: omrpipe editions WORK.json A B MOVEMENT [MOVEMENT ...] --out DIR [--agree-clears]

Where a work has been read from two printed editions (two sources of one manifest, A the
one that reads better as a whole, see `omrpipe scans`), their bars are aligned per
movement and every bar of every part is taken from the edition whose reading passes its
own checks there:

  passes = risk below MARK_RISK, homr = map reader (the reader ran and agrees), homr's
           bar fills the metre (no bar.length mark), the pixel ledger's mismatch signs
           quiet (where `omrpipe ink` ran). --checks picks others; "reader_fill" (the map
           reader's own bar fills the metre) is not a default: where homr and the reader
           agree it marks bars that are wrong in 4 of 96 cases against 15 of 2,226 (combo
           table) and adds a third to the merged marks on the Requiem.

  both pass, same notes      -> taken (from the lower risk; A on a tie), not marked
  one passes                 -> taken from it, not marked (also where they differ)
  both pass, notes differ    -> marked "editions disagree" (one of two good readings
                                is wrong, or the editions print different music)
  neither passes             -> marked "both doubtful"; --agree-clears: not marked
                                where both doubtful readings have the same notes
  only one edition has it    -> taken, marked as the single source marks it (its risk)

"Same notes" is check (e) of R4TH: the bar's (onset, pitch, duration) set, a whole-bar
octave allowed (a tenor clef with or without its 8). The bar map comes from a global
alignment of the two readings (affine gaps: an unread page is one gap, not a shift of
everything after it; R7 compare.py), or from --map (a JSON {movement: [[a_bar|null,
b_bar|null], ...]}).

Layout groups (default Solo/S/A/T/B): where one edition prints the soloists on one staff
and the other gives each singer a staff, a bar whose staffs with notes differ between
the two is compared as the group (the notes of its staffs with notes, in order) and taken
from one edition for all the group's parts.

Writes DIR/mNN.editions.json (every merged bar and part: the edition and bar it comes
from, the status, the mark and why, the notes), DIR/mNN.musicxml (the merged score, the
chosen measures of the two scores in common divisions; not written where a part has
several staffs), DIR/review.json (the marked bars with both readings) and DIR/summary.json
(counts per movement and in all, bars with notes, with 95 % intervals).
Deterministic: the same inputs give the same bytes.
"""
import copy
import json
import math
import os
import sys
from fractions import Fraction

from .risk import MARK_RISK

INK_SIGNS = ("ink.head_unclaimed", "ink.hollow_mismatch", "ink.breve_mismatch", "ink.flag_mismatch",
             "ink.dot_unclaimed", "ink.dot_missing", "ink.acc_unclaimed")
FILL_CODES = ("bar.length", "bar.fill")
GROUPS = (("Solo", "S", "A", "T", "B"),)
CHECKS_ALL = ("risk", "reader", "fill", "reader_fill", "ink")
CHECKS = ("risk", "reader", "fill", "ink")   # reader_fill: measured weak (N1 log note)
GAP_OPEN, GAP_EXT = -1.0, -0.05
STEPS = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}


# ---------------------------------------------------------------- notes of a bar

def parse(token):
    """'1.5:Bb4/0.5' -> (onset, midi, duration); a rest -> (onset, None, duration)."""
    on, rest = token.split(":", 1)
    name, du = rest.rsplit("/", 1)
    if name[0] in "rR":
        return (Fraction(on), None, Fraction(du))
    i = 1
    alter = 0
    while i < len(name) and name[i] in "#b":
        alter += 1 if name[i] == "#" else -1
        i += 1
    return (Fraction(on), 12 * (int(name[i:]) + 1) + STEPS[name[0]] + alter, Fraction(du))


def key_of(tokens):
    """The sounding notes of a bar as a sorted tuple, ('R',) for a bar of rests."""
    return tuple(sorted(n for n in map(parse, tokens or ()) if n[1] is not None)) or ("R",)


def same(a, b):
    """Same notes, a whole-bar octave allowed; None where one is missing."""
    if a is None or b is None:
        return None
    if a == ("R",) or b == ("R",):
        return a == b
    return any(a == tuple(sorted((o, m + k, d) for o, m, d in b)) for k in (0, -12, 12))


# ---------------------------------------------------------------- one edition

def load(job_dir, parts=None):
    """The bars of one job (out/work-bars.json with out/reader.json and out/ink.json):
    [{part: entry}] by bar (index 0 = bar 1); entry = {bar, key, tokens, notes, risk,
    agrees (None: no reader word), fill_ok, ink, marks, page}. None if not read."""
    from .ledger_ink import load_ink
    from .risk import load_reader
    out_dir = os.path.join(job_dir, "out")
    try:
        with open(os.path.join(out_dir, "work-bars.json"), encoding="utf-8") as f:
            wb = json.load(f)
    except (OSError, ValueError):
        return None
    reader = load_reader(out_dir)
    ink = load_ink(out_dir)
    ids = list(wb) if parts is None else list(parts)
    n = max((len(v) for v in wb.values() if isinstance(v, list)), default=0)
    bars = [dict() for _ in range(n)]
    for pi, part in enumerate(ids):
        for b in wb.get(part) or []:
            if not b.get("shown", True):
                continue
            r = reader.get((pi + 1, b["bar"]))
            tokens = b.get("notes", [])
            bars[b["bar"] - 1][part] = {
                "bar": b["bar"], "key": key_of(tokens), "tokens": tokens, "notes": bool(tokens),
                "risk": b.get("risk") or 0, "agrees": None if r is None else bool(r.get("agrees")),
                "fill_ok": None if r is None else r.get("fill_ok"),
                "ink": sorted(s for s in ink.get((pi + 1, b["bar"]), {}) if s in INK_SIGNS),
                "marks": b.get("marks", []), "page": b.get("page")}
    return bars


def doubts(x, mark=MARK_RISK, checks=None):
    """Why a bar's reading does not pass its own checks ([] = it passes). checks: which
    of CHECKS_ALL apply (default CHECKS)."""
    checks = CHECKS if checks is None else checks
    why = []
    if "risk" in checks and x["risk"] >= mark:
        why.append(f"risk {x['risk']:.2f}")
    if "reader" in checks:
        if x["agrees"] is None:
            why.append("no reader word")
        elif not x["agrees"]:
            why.append("homr and the map reader differ")
    if "fill" in checks and any(c in FILL_CODES for c in x.get("marks", ())):
        why.append("homr's bar does not fill the metre")
    if "reader_fill" in checks and x.get("fill_ok") is False:
        why.append("the map reader's bar does not fill the metre")
    if "ink" in checks and x.get("ink"):
        why.append("unexplained ink: " + ", ".join(x["ink"]))
    return why


# ---------------------------------------------------------------- the bar map

def _bar_sim(a, b):
    """1 same notes; 0.7 same rhythm; 0.3 both sounding; 0 one rests."""
    if same(a, b):
        return 1.0
    if a == ("R",) or b == ("R",):
        return 0.0
    if sorted((o, d) for o, _m, d in a) == sorted((o, d) for o, _m, d in b):
        return 0.7
    return 0.3


def sim(x, y, parts=None):
    vs = [_bar_sim(x[p]["key"], y[p]["key"]) for p in (parts or sorted(set(x) & set(y)))
          if p in x and p in y]
    if not vs:
        return 0.0
    return 2 * sum(vs) / len(vs) - 1


def align(a, b, parts=None, gap_open=GAP_OPEN, gap_ext=GAP_EXT):
    """Global alignment with affine gaps (Gotoh) of two bar lists: [(a_bar|None,
    b_bar|None)], 1-based. A page one reading lost is one gap, not a shift."""
    n, m = len(a), len(b)
    neg = -1e9
    M = [[neg] * (m + 1) for _ in range(n + 1)]
    X = [[neg] * (m + 1) for _ in range(n + 1)]
    Y = [[neg] * (m + 1) for _ in range(n + 1)]
    M[0][0] = 0.0
    for i in range(1, n + 1):
        X[i][0] = gap_open + (i - 1) * gap_ext
    for j in range(1, m + 1):
        Y[0][j] = gap_open + (j - 1) * gap_ext
    for i in range(1, n + 1):
        for j in range(1, m + 1):
            s = sim(a[i - 1], b[j - 1], parts)
            M[i][j] = s + max(M[i - 1][j - 1], X[i - 1][j - 1], Y[i - 1][j - 1])
            X[i][j] = max(M[i - 1][j] + gap_open, X[i - 1][j] + gap_ext, Y[i - 1][j] + gap_open)
            Y[i][j] = max(M[i][j - 1] + gap_open, Y[i][j - 1] + gap_ext, X[i][j - 1] + gap_open)
    out, i, j = [], n, m
    st = max((M[n][m], 0), (X[n][m], 1), (Y[n][m], 2))[1]
    while i or j:
        if i == 0:
            st = 2
        elif j == 0:
            st = 1
        if st == 0:
            prev = [(M[i - 1][j - 1], 0), (X[i - 1][j - 1], 1), (Y[i - 1][j - 1], 2)]
            out.append((i, j))
            i, j = i - 1, j - 1
        elif st == 1:
            prev = [(M[i - 1][j] + gap_open, 0), (X[i - 1][j] + gap_ext, 1), (Y[i - 1][j] + gap_open, 2)]
            out.append((i, None))
            i -= 1
        else:
            prev = [(M[i][j - 1] + gap_open, 0), (Y[i][j - 1] + gap_ext, 2), (X[i][j - 1] + gap_open, 1)]
            out.append((None, j))
            j -= 1
        st = max(prev)[1]
    return out[::-1]


# ---------------------------------------------------------------- the choice

def choose(xa, xb, agree, mark=MARK_RISK, agree_clears=False, checks=None):
    """The choice for one bar of one part (or one layout group): xa, xb the two
    readings' entries (None: that edition has no such bar), agree: same notes.
    -> {"take": "a"|"b", "status", "mark", "why"}."""
    if xa is None or xb is None:
        x, side = (xa, "a") if xb is None else (xb, "b")
        d = doubts(x, mark, checks)
        marked = x["risk"] >= mark
        return {"take": side, "status": f"only_{side}", "mark": marked,
                "why": ("one edition only; " + "; ".join(d)) if marked else "one edition only"}
    da, db = doubts(xa, mark, checks), doubts(xb, mark, checks)
    lower = "b" if xb["risk"] < xa["risk"] else "a"
    if not da and not db:
        if agree:
            return {"take": lower, "status": "both_pass", "mark": False, "why": "both editions pass and agree"}
        return {"take": lower, "status": "both_pass_differ", "mark": True,
                "why": "both editions pass their checks but read different notes"}
    if not da or not db:
        side = "a" if not da else "b"
        other = db if side == "a" else da
        return {"take": side, "status": f"{side}_passes", "mark": False,
                "why": (f"only edition {side.upper()} passes (the other: {'; '.join(other)})"
                        + ("; they agree" if agree else "; they differ"))}
    if agree and agree_clears:
        return {"take": lower, "status": "both_doubtful_agree", "mark": False,
                "why": "both doubtful, but the two editions read the same notes"}
    return {"take": lower, "status": "both_doubtful_agree" if agree else "both_doubtful", "mark": True,
            "why": f"both editions doubtful (A: {'; '.join(da)}; B: {'; '.join(db)})"
                   + ("; same notes" if agree else "; different notes")}


def _group_entry(x, members):
    """A layout group's staffs with notes as one entry (risk: the highest; agrees: all)."""
    sung = [x[p] for p in members if p in x and x[p]["notes"]]
    if not sung:
        return None
    return {"bar": sung[0]["bar"], "key": tuple(s["key"] for s in sung), "notes": True,
            "risk": max(s["risk"] for s in sung),
            "agrees": None if any(s["agrees"] is None for s in sung) else all(s["agrees"] for s in sung),
            "fill_ok": False if any(s.get("fill_ok") is False for s in sung) else True,
            "ink": sorted({i for s in sung for i in s["ink"]}),
            "marks": sorted({c for s in sung for c in s["marks"]}), "page": sung[0]["page"]}


def merge_movement(a, b, pairs, parts, groups=GROUPS, mark=MARK_RISK, agree_clears=False, checks=None):
    """The merged bars of one movement: [{"bar", "a", "b", "parts": {part: choice}}],
    choice = choose()'s dict + "src_bar", "notes" (tokens), "risk", "has_notes", "agree"."""
    rows = []
    for n, (i, j) in enumerate(pairs, 1):
        xa = a[i - 1] if i else {}
        xb = b[j - 1] if j else {}
        out = {}
        done = set()
        for g in groups:
            members = [p for p in g if p in parts]
            la = tuple(p for p in members if p in xa and xa[p]["notes"])
            lb = tuple(p for p in members if p in xb and xb[p]["notes"])
            if not (i and j) or la == lb or not la or not lb:
                continue
            ga, gb = _group_entry(xa, members), _group_entry(xb, members)
            agree = len(ga["key"]) == len(gb["key"]) and all(same(p, q) for p, q in zip(ga["key"], gb["key"]))
            c = choose(ga, gb, agree, mark, agree_clears, checks)
            c["why"] = "layout group " + "/".join(members) + ": " + c["why"]
            src = xa if c["take"] == "a" else xb
            for p in members:
                e = src.get(p)
                out[p] = dict(c, src_bar=(i if c["take"] == "a" else j), notes=e["tokens"] if e else [],
                              risk=e["risk"] if e else 0, has_notes=bool(e and e["notes"]), agree=agree,
                              group=True)
            done |= set(members)
        for p in parts:
            if p in done:
                continue
            ea, eb = xa.get(p), xb.get(p)
            if ea is None and eb is None:
                continue
            agree = bool(same(ea["key"], eb["key"])) if ea and eb else None
            c = choose(ea, eb, agree, mark, agree_clears, checks)
            e = ea if c["take"] == "a" else eb
            out[p] = dict(c, src_bar=e["bar"], notes=e["tokens"], risk=e["risk"],
                          has_notes=bool((ea and ea["notes"]) or (eb and eb["notes"])), agree=agree)
        rows.append({"bar": n, "a": i, "b": j, "parts": out})
    return rows


def wilson(k, n, z=1.96):
    if not n:
        return [0.0, 1.0]
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return [round(max(0.0, c - h), 4), round(min(1.0, c + h), 4)]


def summarize(rows, a_bars=None, b_bars=None, mark=MARK_RISK):
    """Counts over the part-bars with notes: merged marked share, by status and by the
    edition taken; and each edition alone over the same paired part-bars."""
    c = {"part_bars": 0, "marked": 0, "status": {}, "taken": {"a": 0, "b": 0}, "paired": 0,
         "paired_marked": 0, "a_alone_marked": 0, "b_alone_marked": 0}
    for r in rows:
        for p, x in sorted(r["parts"].items()):
            if not x["has_notes"]:
                continue
            c["part_bars"] += 1
            c["marked"] += x["mark"]
            c["status"][x["status"]] = c["status"].get(x["status"], 0) + 1
            c["taken"][x["take"]] += 1
            if r["a"] and r["b"] and a_bars is not None and b_bars is not None:
                ea, eb = a_bars[r["a"] - 1].get(p), b_bars[r["b"] - 1].get(p)
                if ea and eb:
                    c["paired"] += 1
                    c["paired_marked"] += x["mark"]
                    c["a_alone_marked"] += ea["risk"] >= mark
                    c["b_alone_marked"] += eb["risk"] >= mark
    c["marked_share"] = [round(c["marked"] / max(c["part_bars"], 1), 4)] + wilson(c["marked"], c["part_bars"])
    return c


# ---------------------------------------------------------------- the merged score

def _divisions(roots):
    vals = {int(d.text) for r in roots for d in r.iter("divisions") if d.text}
    out = 1
    for v in vals:
        out = out * v // math.gcd(out, v)
    return out


def _octave_down(bar):
    """The notes of a Bar (assemble) an octave lower (a tenor read without the 8 of its clef)."""
    for e in bar.evs:
        if e.note:
            o = e.el.find("pitch/octave")
            if o is not None:
                o.text = str(int(o.text) - 1)


def write_musicxml(rows, scores, parts, path, title=""):
    """The merged score: the chosen measures of the two editions' score.musicxml (scores
    {"a": path, "b": path}), parts in manifest order, common divisions. False (nothing
    written) where a score is missing or a part has several staffs."""
    import xml.etree.ElementTree as ET
    from . import assemble
    roots = {}
    for side, p in scores.items():
        if not p or not os.path.exists(p):
            return False
        roots[side] = ET.parse(p).getroot()
    if any(int(s.text) > 1 for r in roots.values() for s in r.iter("staves") if s.text):
        return False
    div = _divisions(roots.values())
    bars = {}
    for side, root in roots.items():
        mine = []
        for part in root.findall("part"):
            assemble.rescale(part, div)
            mine.append([assemble.Bar(m) for m in part.findall("measure")])
        bars[side] = mine
    out = [assemble.Part([], name) for name in parts]
    for r in rows:
        chosen = {}
        for pi, p in enumerate(parts):
            x = r["parts"].get(p)
            src = bars[x["take"]][pi] if x and pi < len(bars[x["take"]]) else None
            if x and src is not None and 0 < x["src_bar"] <= len(src):
                bar = copy.deepcopy(src[x["src_bar"] - 1])
                bar.lead = [el for el in bar.lead if el.tag != "print"]   # page layout of one print
                if "work.clef_octave_from_manifest" in x.get("marks", ()):
                    _octave_down(bar)
                chosen[pi] = bar
        length = max([b.length for b in chosen.values()] + [0])
        for b in chosen.values():          # the editions' bars may differ in length: pad to the longest
            b.length = length
        for pi in range(len(parts)):
            out[pi].bars.append(chosen.get(pi) or assemble._rest_bar(length or div * 4))
    header = roots["a"]
    root = assemble._build_root(out, list(parts), header, title, False, 0, len(rows))
    assemble.write_xml(root, path)
    return True


# ---------------------------------------------------------------- the command

def _review_item(m, r, p, x, a, b):
    item = {"movement": m, "bar": r["bar"], "part": p, "status": x["status"], "why": x["why"],
            "take": x["take"], "a_bar": r["a"], "b_bar": r["b"]}
    for side, bars, k in (("a", a, r["a"]), ("b", b, r["b"])):
        e = bars[k - 1].get(p) if k else None
        if e:
            item[side] = {"notes": e["tokens"], "risk": e["risk"], "page": e["page"],
                          "agrees": e["agrees"]}
    return item


def run(work, a_name, b_name, movements, out, bar_map=None, agree_clears=False, musicxml_too=True,
        checks=None):
    from . import work as W
    os.makedirs(out, exist_ok=True)
    parts = [p["id"] for p in work["parts"]]
    checks = CHECKS if checks is None else tuple(checks)
    review, summary = [], {"a": a_name, "b": b_name, "agree_clears": agree_clears, "checks": list(checks),
                           "movements": {}}
    for mv in movements:
        m = int(mv)
        ja, jb = W.job_dir(work, a_name, m), W.job_dir(work, b_name, m)
        a, b = load(ja, parts), load(jb, parts)
        if a is None or b is None:
            summary["movements"][str(m)] = {"skipped": f"no reading of {a_name if a is None else b_name}"}
            continue
        pairs = [tuple(x) for x in bar_map[str(m)]] if bar_map and str(m) in bar_map else align(a, b, parts)
        rows = merge_movement(a, b, pairs, parts, agree_clears=agree_clears, checks=checks)
        for r in rows:
            for p, x in r["parts"].items():
                src = a if x["take"] == "a" else b
                e = src[x["src_bar"] - 1].get(p) if x["src_bar"] else None
                x["marks"] = e["marks"] if e else []
                x["edition"] = a_name if x["take"] == "a" else b_name
                if x["mark"]:
                    review.append(_review_item(m, r, p, x, a, b))
        with open(os.path.join(out, f"m{m:02d}.editions.json"), "w", encoding="utf-8") as f:
            json.dump({"a": a_name, "b": b_name, "movement": m, "bars": rows}, f, indent=0, sort_keys=True)
            f.write("\n")
        written = False
        if musicxml_too:
            written = write_musicxml(rows, {"a": os.path.join(ja, "out", "score.musicxml"),
                                            "b": os.path.join(jb, "out", "score.musicxml")},
                                     parts, os.path.join(out, f"m{m:02d}.musicxml"),
                                     title=next((x.get("title", "") for x in work["movements"]
                                                 if int(x["nr"]) == m), ""))
        s = summarize(rows, a, b)
        s["musicxml"] = written
        summary["movements"][str(m)] = s
    tot = {"part_bars": 0, "marked": 0, "paired": 0, "paired_marked": 0, "a_alone_marked": 0,
           "b_alone_marked": 0}
    for s in summary["movements"].values():
        for k in tot:
            tot[k] += s.get(k, 0)
    tot["marked_share"] = [round(tot["marked"] / max(tot["part_bars"], 1), 4)] + wilson(tot["marked"], tot["part_bars"])
    summary["all"] = tot
    with open(os.path.join(out, "review.json"), "w", encoding="utf-8") as f:
        json.dump({"a": a_name, "b": b_name, "items": review}, f, indent=0, sort_keys=True)
        f.write("\n")
    with open(os.path.join(out, "summary.json"), "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=1, sort_keys=True)
        f.write("\n")
    return summary


def main(a):
    from . import work as W
    work = W.load(a.manifest)
    bar_map = None
    if a.map:
        with open(a.map, encoding="utf-8") as f:
            bar_map = json.load(f)
    checks = a.checks.split(",") if a.checks else None
    s = run(work, a.a, a.b, a.movements, a.out, bar_map, a.agree_clears, not a.no_musicxml, checks)
    t = s["all"]
    print(f"merged {a.a}+{a.b}: {t['marked']}/{t['part_bars']} part-bars with notes marked "
          f"({100 * t['marked_share'][0]:.1f} % [{100 * t['marked_share'][1]:.1f}-{100 * t['marked_share'][2]:.1f}]); "
          f"paired {t['paired']}: merged {t['paired_marked']}, {a.a} alone {t['a_alone_marked']}, "
          f"{a.b} alone {t['b_alone_marked']} marked", file=sys.stderr)
    return 0
