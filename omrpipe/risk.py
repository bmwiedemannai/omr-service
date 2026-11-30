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
    path = path or MODEL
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
        mine = out.get(k)
        if mine is None:
            out[k] = dict(value)
        else:
            mine["agrees"] = mine["agrees"] and value["agrees"]
            mine["fill_ok"] = mine["fill_ok"] and value["fill_ok"]
            mine["conf"] = min(mine["conf"], value["conf"])
            mine["reading"] += " | " + value["reading"]
    return out


def bar_fill(score):
    """{(part, bar): True} for the bars in which a voice does not fill the metre.
    Not said of the first and the last bar of a part (upbeat and its complement) and
    of a voice that rests the whole bar."""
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
        if (part, bar, voice) in whole or bar == 0 or bar + 1 >= score.bars[part]:
            continue
        want = None
        for start, value in at.get(part, []):
            if start <= bar:
                want = value
        if want is not None and length != want:
            bad[(part, bar)] = True
    return bad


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
    reader = row.get("reader")         # the map reader (E11c) on the same staff, if it ran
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
    mine = [(z, x) for z, x in scored if x]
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
