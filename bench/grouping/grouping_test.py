#!/usr/bin/env python3
"""Is the engine the right voting unit when a bar has several takes?

usage: python -I grouping_test.py [--root /home/tester/git/music]

Tests the claim of DESIGN.md ("Vote and risk", grouping with takes) on the
BWV 248 voices: two scans of the same engraving (bga, bga2 = two takes),
each read by homr, plus a second engine (Audiveris).  Three ways of
combining the whole-bar readings are compared against the checked text, and
the dependence between readings is measured directly.  Read-only: prints a
report to stdout, writes nothing.  README.md explains the sets and the
result.

Paths below ROOT:
  partitur/BWV248/gemeinfrei/scripts/merge.py   load, key, align (imported)
  partitur/BWV248/gemeinfrei/data/NN/voices     the checked text (NBA)
  work/corpus/edtruth/truth.jsonl, visual.json  what the BGA prints per bar
  work/norm, work/norm_excluded                 readings of movement 1
  work/mvt/NR/norm                              readings of the others
"""
import argparse
import glob
import json
import os
import sys
from fractions import Fraction

ENGINES = ("homr", "aud")          # tie order: homr first
TAKES = ("bga", "bga2", "nba")     # tie order: lower take first
NAMES = "C C# D D# E F F# G G# A A# B".split()


# ---------------------------------------------------------------- voting --

def plurality(votes):
    """votes: [(weight, order, reading)].  The reading with the most weight;
    ties go to the reading whose first supporter comes first in `order`."""
    score, first = {}, {}
    for w, o, k in votes:
        score[k] = score.get(k, 0) + w
        first[k] = min(first.get(k, o), o)
    return min(score, key=lambda k: (-score[k], first[k]))


def engine_first(r):
    """Each engine settles its takes (majority, tie -> first take), then
    the engines vote (tie -> homr).  Voters = engines."""
    top = []
    for e in ENGINES:
        vs = [(1, TAKES.index(t), k) for (e_, t), k in r.items() if e_ == e]
        if vs:
            top.append((1, ENGINES.index(e), plurality(vs)))
    return plurality(top), len({k for _w, _o, k in top}) > 1


def take_first(r):
    """Each take settles its engines (tie -> homr), then the takes vote
    (tie -> lower take).  Voters = takes."""
    top = []
    for t in TAKES:
        vs = [(1, ENGINES.index(e), k) for (e, t_), k in r.items() if t_ == t]
        if vs:
            top.append((1, TAKES.index(t), plurality(vs)))
    return plurality(top), len({k for _w, _o, k in top}) > 1


def flat(r):
    """Every (engine, take) reading has one vote (tie -> homr, then lower
    take).  Voters = readings."""
    vs = [(1, (ENGINES.index(e), TAKES.index(t)), k) for (e, t), k in r.items()]
    return plurality(vs), len(set(r.values())) > 1


def engine_shared(r):
    """As merge.tally treats the scans of one edition: every reading votes,
    with weight 1 / (number of readings of its engine).  Voters = readings."""
    n = {e: sum(1 for e_, _t in r if e_ == e) for e in ENGINES}
    vs = [(Fraction(1, n[e]), (ENGINES.index(e), TAKES.index(t)), k)
          for (e, t), k in r.items()]
    return plurality(vs), len(set(r.values())) > 1


SCHEMES = (("1 engine-first", engine_first),
           ("1b engine-shared (merge.tally weights)", engine_shared),
           ("2 take-first", take_first),
           ("3 flat", flat))


# ------------------------------------------------------------------ data --

def parse_fmt(s):
    """merge.fmt string -> merge.key form (onsets run from 0)."""
    if s == "R":
        return ("R",)
    out, on = [], Fraction(0)
    for tok in s.split():
        nm, _, du = tok.partition("/")
        du = Fraction(du)
        if nm == "r":
            p = None
        else:
            i = 2 if nm[1] == "#" else 1
            p = NAMES.index(nm[:i]) + 12 * (int(nm[i:]) + 1)
        out.append((on, p, du))
        on += du
    return tuple(out)


def load_bars(root, merge):
    """One record per bar of data/: the text of each edition and every
    reading aligned to the checked bars (merge.align, as bga2_vs_bga.py)."""
    work = os.path.join(root, "work")
    data = os.path.join(root, "partitur", "BWV248", "gemeinfrei", "data")
    et = os.path.join(work, "corpus", "edtruth")
    printed = {}
    for line in open(os.path.join(et, "truth.jsonl")):
        t = json.loads(line)
        printed[(t["mvt"], t["voice"], t["bar"], t["edition"])] = t["truth"]
    seen = {(v["mvt"], v["voice"], v["bar"])
            for v in json.load(open(os.path.join(et, "visual.json")))
            if v["edition"] == "BGA" and v["status"] == "omr_error"}
    bars, files = [], {}
    for ddir in sorted(glob.glob(os.path.join(data, "[0-9][0-9]"))):
        nr = int(os.path.basename(ddir))
        dirs = [os.path.join(work, "norm"), os.path.join(work, "norm_excluded")] \
            if nr == 1 else [os.path.join(work, "mvt", str(nr), "norm")]
        for vf in sorted(glob.glob(os.path.join(ddir, "voices", "*.json"))):
            v = os.path.basename(vf)[:-5]
            ck = [merge.key(m) for m in merge.load(vf)]
            # truth.jsonl was built from an earlier state of data/: a voice
            # whose bars no longer match it may be shifted by a bar
            stale = any(printed.get((nr, v, b + 1, "NBA"), merge.fmt(k))
                        != merge.fmt(k) for b, k in enumerate(ck))
            reads = {}
            for e in ENGINES:
                for t in TAKES:
                    for d in dirs:
                        f = os.path.join(d, f"{t}-{e}-{v}.json")
                        if os.path.exists(f):
                            ks = [merge.key(m) for m in merge.load(f)]
                            idx, _cost = merge.align(ks, ck)
                            reads[(e, t)] = [None if i is None else ks[i]
                                             for i in idx]
                            files[(e, t)] = files.get((e, t), 0) + 1
            for b, k in enumerate(ck):
                tn = printed.get((nr, v, b + 1, "NBA"))
                tb = printed.get((nr, v, b + 1, "BGA"))
                bars.append({
                    "mvt": nr, "voice": v, "bar": b + 1, "stale": stale,
                    # BGA text: the checked bar where the BGA prints the NBA
                    # text, its own text where it is a known variant, None
                    # where nobody knows
                    "bga": None if tb is None else k if tb == tn
                    else parse_fmt(tb),
                    "same_text": tb is not None and tb == tn,
                    "open": tb is None and (nr, v, b + 1, "BGA") in printed,
                    "seen": (nr, v, b + 1) in seen,
                    "r": {et_: x[b] for et_, x in reads.items()
                          if x[b] is not None}})
    return bars, files


def c_sharp_only(r, t):
    """The reading r differs from the text t only by C naturals that are C
    sharps (homr drops the C sharp of the key under the old soprano and
    tenor clefs; merge.py has --fuzzy-c for it)."""
    if r == t or r == ("R",) or t == ("R",) or len(r) != len(t):
        return False
    return all(a[0] == b[0] and a[2] == b[2] and
               (a[1] == b[1] or (a[1] is not None and b[1] is not None and
                                 a[1] % 12 == 0 and b[1] == a[1] + 1))
               for a, b in zip(r, t))


def other_length(r, t):
    """r does not have the bar length of the text: no print variant."""
    return r != ("R",) and t != ("R",) and \
        sum(e[2] for e in r) != sum(e[2] for e in t)


def transposed(r, t):
    """r is the text t with every note moved the same way: the same
    interval to within a semitone (a shift by staff steps, as under a wrong
    clef, or by octaves) and more than a semitone."""
    if r == ("R",) or t == ("R",) or len(r) != len(t) or \
            any(a[0] != b[0] or a[2] != b[2] or (a[1] is None) != (b[1] is None)
                for a, b in zip(r, t)):
        return False
    d = {a[1] - b[1] for a, b in zip(r, t) if a[1] is not None}
    return bool(d) and min(d) * max(d) > 0 and max(d) - min(d) <= 1 and \
        max(abs(x) for x in d) >= 2


def forgive_c(sel, voters):
    """Copy of the bars with every C-natural-for-C-sharp reading repaired."""
    out = []
    for b in sel:
        b = dict(b)
        b["r"] = {x: b["bga"] if x in voters and c_sharp_only(k, b["bga"])
                  else k for x, k in b["r"].items()}
        out.append(b)
    return out


# ---------------------------------------------------------------- report --

def pct(a, b):
    return f"{100 * a / b:.1f} %" if b else "-"


def table(head, rows):
    print("| " + " | ".join(head) + " |")
    print("|" + "---|" * len(head))
    for r in rows:
        print("| " + " | ".join(str(x) for x in r) + " |")
    print()


def accuracy(sel, voters):
    rows = []
    sung = [b for b in sel if b["bga"] != ("R",)]
    for et_ in voters:
        n = len(sel)
        ok = sum(1 for b in sel if b["r"][et_] == b["bga"])
        oks = sum(1 for b in sung if b["r"][et_] == b["bga"])
        rows.append((f"{et_[0]} on {et_[1]}", n, n - ok, pct(n - ok, n),
                     len(sung), len(sung) - oks, pct(len(sung) - oks, len(sung))))
    table(("reading", "bars", "wrong", "wrong %", "sung bars", "wrong",
           "wrong %"), rows)


def dependence(sel, pairs):
    """P(Y wrong | X wrong) against P(Y wrong | X right), and how often Y
    repeats X's wrong reading note for note (what a vote cannot see)."""
    rows = []
    for what, x, y in pairs:
        xw = [b for b in sel if b["r"][x] != b["bga"]]
        xr = [b for b in sel if b["r"][x] == b["bga"]]
        yw_xw = sum(1 for b in xw if b["r"][y] != b["bga"])
        yw_xr = sum(1 for b in xr if b["r"][y] != b["bga"])
        same = sum(1 for b in xw if b["r"][y] == b["r"][x])
        rows.append((what, f"{x[0]} {x[1]}", f"{y[0]} {y[1]}", len(sel),
                     len(xw), f"{yw_xr}/{len(xr)} = {pct(yw_xr, len(xr))}",
                     f"{yw_xw}/{len(xw)} = {pct(yw_xw, len(xw))}",
                     f"{same}/{len(xw)} = {pct(same, len(xw))}"))
    table(("relation", "X", "Y", "bars", "X wrong", "P(Y wrong given X right)",
           "P(Y wrong given X wrong)", "P(Y = X given X wrong)"), rows)
    # the other way round: what is an agreement worth?
    rows = []
    for what, x, y in pairs:
        agree = [b for b in sel if b["r"][x] == b["r"][y]]
        bad = sum(1 for b in agree if b["r"][x] != b["bga"])
        xw = sum(1 for b in sel if b["r"][x] != b["bga"])
        yw = sum(1 for b in sel if b["r"][y] != b["bga"])
        both = sum(1 for b in sel if b["bga"] not in (b["r"][x], b["r"][y]))
        rows.append((what, f"{x[0]} {x[1]}", f"{y[0]} {y[1]}", both,
                     f"{xw * yw / len(sel):.1f}", len(agree), bad,
                     pct(bad, len(agree))))
    table(("relation", "X", "Y", "both wrong", "expected if independent",
           "bars where X = Y", "agreed bar is wrong", "share"), rows)


def schemes(sel, voters):
    rows = []
    for name, fn in SCHEMES:
        wrong = miss = false = flagged = 0
        for b in sel:
            win, flag = fn({et_: b["r"][et_] for et_ in voters})
            bad = win != b["bga"]
            wrong += bad
            flagged += flag
            miss += bad and not flag
            false += flag and not bad
        n = len(sel)
        rows.append((name, n, wrong, pct(wrong, n), miss, false,
                     pct(false, n - wrong), pct(flagged, n)))
    table(("scheme", "bars", "wrong winners", "wrong %", "wrong, not flagged",
           "correct, flagged", "of the correct bars", "bars flagged"), rows)


def floor(sel, voters):
    n = sum(1 for b in sel if len({b["r"][et_] for et_ in voters}) == 1
            and b["r"][voters[0]] != b["bga"])
    print(f"Floor: in {n} of {len(sel)} bars all {len(voters)} readings agree "
          "on the same wrong bar; no grouping can flag these.\n")


def split_takes(sel, x1, x2, others):
    """Bars where one engine's two takes disagree: which take is right, and
    does the other engine point to it?"""
    rows = []
    for name, right in (("take 1 right", lambda b: b["r"][x1] == b["bga"]),
                        ("take 2 right", lambda b: b["r"][x2] == b["bga"]),
                        ("neither right", lambda b: b["bga"] not in
                         (b["r"][x1], b["r"][x2]))):
        bs = [b for b in sel if b["r"][x1] != b["r"][x2] and right(b)]
        good = sum(1 for b in bs if any(b["r"][o] == b["bga"] for o in others))
        bad = sum(1 for b in bs if any(b["r"][o] in (b["r"][x1], b["r"][x2])
                                       and b["r"][o] != b["bga"]
                                       for o in others))
        rows.append((name, len(bs), good, bad))
    table(("homr's two takes disagree", "bars",
           "Audiveris has the right reading",
           "Audiveris repeats a wrong homr reading"), rows)


def caveat(name, sel, x1, x2):
    """How sure is the BGA text where homr repeats a wrong reading?"""
    xw = [b for b in sel if b["r"][x1] != b["bga"]]
    rep = [b for b in xw if b["r"][x2] == b["r"][x1]]
    kinds = [0, 0, 0, 0]
    for b in rep:
        r = b["r"][x1]
        kinds[0 if other_length(r, b["bga"]) else 1 if b["seen"] else
              2 if c_sharp_only(r, b["bga"]) else 3] += 1
    return (name, len(xw), len(rep), *kinds,
            f"{len(rep) - kinds[3]}/{len(xw) - kinds[3]} = "
            f"{pct(len(rep) - kinds[3], len(xw) - kinds[3])}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default="/home/tester/git/music")
    root = ap.parse_args().root
    sys.path.insert(0, os.path.join(root, "partitur", "BWV248", "gemeinfrei",
                                    "scripts"))
    sys.dont_write_bytecode = True     # read-only: no .pyc next to merge.py
    import merge
    bars, files = load_bars(root, merge)
    H1, H2, H3 = ("homr", "bga"), ("homr", "bga2"), ("homr", "nba")
    A1, A2, A3 = ("aud", "bga"), ("aud", "bga2"), ("aud", "nba")

    print("# Grouping test: engine-first, take-first or flat\n")
    print("Flag = the scheme's voters do not all agree. Voters are the "
          "engines (1), the takes (2) or all readings (1b, 3).\n")
    print("## Readings found (voice files)\n")
    table(("engine", "take", "voice files"),
          [(e, t, files[(e, t)]) for e in ENGINES for t in TAKES
           if (e, t) in files])
    orch = glob.glob(os.path.join(root, "work", "orch", "*", "norm",
                                  "bga*-gamera-*.json"))
    print(f"gamera: no reading of a voice; {len(orch)} readings of orchestra "
          "staves on bga/bga2 (work/orch), which have no checked text.\n")

    print("## Bars\n")
    usable = [b for b in bars if not b["stale"] and b["bga"] is not None]
    table(("step", "bars"), [
        ("checked bars in data/", len(bars)),
        ("voice no longer matches truth.jsonl (dropped)",
         sum(b["stale"] for b in bars)),
        ("BGA not in truth.jsonl (dropped)",
         sum(1 for b in bars if not b["stale"] and b["bga"] is None
             and not b["open"])),
        ("BGA text undecided in truth.jsonl (dropped)",
         sum(1 for b in bars if not b["stale"] and b["open"])),
        ("BGA text known", len(usable)),
        ("of these: BGA prints a variant",
         sum(1 for b in usable if not b["same_text"]))])

    # ---- set A: the same two takes read by both engines
    va = (H1, H2, A1, A2)
    a_all = [b for b in usable if b["mvt"] == 1]
    a = [b for b in a_all if all(x in b["r"] for x in va)]
    print("## Set A: movement 1, BGA, both engines on both takes\n")
    print(f"{len(a)} bars with all four readings "
          f"({len(a_all) - len(a)} dropped: a reading has no bar there), "
          f"{sum(1 for b in a if b['bga'] != ('R',))} of them sung.\n")
    accuracy(a, va)
    dependence(a, (("same engine, other take", H1, H2),
                   ("same engine, other take", A1, A2),
                   ("other engine, same take", H1, A1),
                   ("other engine, same take", H2, A2),
                   ("other engine, other take", H1, A2)))
    print("All bars:\n")
    schemes(a, va)
    floor(a, va)
    split_takes(a, H1, H2, (A1, A2))
    print("Sung bars only:\n")
    a_s = [b for b in a if b["bga"] != ("R",)]
    schemes(a_s, va)
    floor(a_s, va)
    print("### Set A again, C natural for C sharp forgiven in every reading\n")
    print("homr drops the C sharp of the key under the BGA's soprano and "
          "tenor clefs (merge.py --fuzzy-c). This one known defect is most "
          "of homr's repeated errors in set A, so the set is counted again "
          "without it.\n")
    a_c = forgive_c(a, va)
    dependence(a_c, (("same engine, other take", H1, H2),
                     ("same engine, other take", A1, A2),
                     ("other engine, same take", H1, A1),
                     ("other engine, same take", H2, A2)))
    schemes(a_c, va)
    floor(a_c, va)

    # ---- set B: second engine only on another print of the same text
    vb = (H1, H2, A3)
    b_all = [b for b in usable if b["mvt"] != 1 and b["same_text"]]
    bb = [b for b in b_all if all(x in b["r"] for x in vb + (H3,))]
    print("## Set B: movements 2-64, homr on bga and bga2, Audiveris on nba "
          "only\n")
    print(f"{len(bb)} bars where the BGA prints the NBA text and all readings "
          f"exist ({len(b_all) - len(bb)} dropped: a reading has no bar "
          f"there), {sum(1 for b in bb if b['bga'] != ('R',))} of them sung.\n")
    accuracy(bb, vb + (H3,))
    dependence(bb, (("same engine, other take", H1, H2),
                    ("other engine, same take (nba)", H3, A3),
                    ("same engine, other print", H1, H3),
                    ("other engine, other print", H1, A3)))
    print("All bars (voters: homr bga, homr bga2, aud nba). Every take has "
          "one reading here, so take-first and flat are the same vote; this "
          "set cannot tell their flags apart.\n")
    schemes(bb, vb)
    floor(bb, vb)
    split_takes(bb, H1, H2, (A3,))
    print("Sung bars only:\n")
    b_s = [b for b in bb if b["bga"] != ("R",)]
    schemes(b_s, vb)
    floor(b_s, vb)

    # ---- how sure is the BGA text where homr repeats a wrong reading?
    print("## Caveat: is a repeated homr reading an error or a BGA variant?\n")
    print("The BGA text is the NBA text unless truth.jsonl says otherwise. "
          "Where homr reads the same bar on both scans and it is not the "
          "text, that verdict rests on:\n")
    table(("set", "homr bga wrong", "bga2 repeats it",
           "bar length is not the text's (no variant possible)",
           "checked by eye (visual.json)",
           "C natural for C sharp (known defect)",
           "detector only (could hide a variant)",
           "P(Y = X given X wrong) if all of the last column were variants"),
          [caveat("A", a, H1, H2), caveat("B", bb, H1, H2)])
    print("Where homr and Audiveris agree on a wrong bar of the same take:\n")
    rows = []
    for name, sel, x, y in (("A", a, H1, A1), ("A", a, H2, A2),
                            ("B", bb, H3, A3)):
        bad = [b for b in sel if b["r"][x] == b["r"][y] != b["bga"]]
        tr = sum(1 for b in bad if transposed(b["r"][x], b["bga"]))
        cs = sum(1 for b in bad if c_sharp_only(b["r"][x], b["bga"]))
        rows.append((name, x[1], len(bad), cs, tr, len(bad) - cs - tr))
    table(("set", "take", "bars", "C natural for C sharp",
           "whole bar transposed", "other"), rows)


if __name__ == "__main__":
    main()
