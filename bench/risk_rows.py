#!/usr/bin/env python3
"""Rows for the risk model (omrpipe/risk.py) from a bench run of the pipeline.

usage: bench/risk_rows.py RESULTS.json OUT.json [--out-dir bench/out/NAME]

One row per bar of every case that has a truth and one staff per part: what the risk
model sees of the bar and whether it is right. The cases of one piece (clean, scan,
photo, takes) and all synthetic cases form one source each, so that leaving a source
out leaves nothing of it in.
"""
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
from omrpipe import musicxml, risk  # noqa: E402

FAMILY = (("synth-", "bench/synth"), ("bwv66", "bench/bwv66"), ("bwv248-", "bench/bwv248-nba-score"))


def family(case):
    return next((name for prefix, name in FAMILY if case.startswith(prefix)), "bench/" + case)


def main():
    results, out = sys.argv[1], sys.argv[2]
    root = sys.argv[4] if len(sys.argv) > 4 and sys.argv[3] == "--out-dir" else \
        os.path.join(HERE, "out", os.path.basename(results)[:-5])
    with open(results, encoding="utf-8") as f:
        cases = json.load(f)["results"]
    if isinstance(cases, list):
        cases = {c["name"]: c for c in cases}
    rows = []
    for case in sorted(cases):
        v = cases[case]
        truth = v.get("truth")
        job = os.path.join(root, case, "out")
        if not truth or "differences" not in truth or set(v["found"]["staves_per_part"]) != {1} \
                or not os.path.exists(os.path.join(job, "bars.json")):
            continue
        wrong = {(d["staff"], d["bar"]) for d in truth["differences"] if d["bar"]}
        score = musicxml.read(os.path.join(job, "score.musicxml"))
        fill = risk.bar_fill(score)
        shape = risk.shape_signs(score, risk.notations(os.path.join(job, "score.musicxml")))   # R6b
        sounding = {}
        for n in score.notes:
            if n.midi is not None and not n.grace:
                sounding.setdefault((n.part, n.bar), []).append(n)
        with open(os.path.join(job, "bars.json"), encoding="utf-8") as f:
            bar_rows = {(r["part"], r["bar"]): r for r in json.load(f)["bars"]}
        for key, value in risk.load_reader(job).items():      # the map reader, where it ran
            if key in bar_rows:
                bar_rows[key] = dict(bar_rows[key], reader=value)
        verdicts = {}
        if os.path.exists(os.path.join(job, "check.json")):
            with open(os.path.join(job, "check.json"), encoding="utf-8") as f:
                for key, value in sorted(json.load(f)["bars"].items()):
                    m = re.fullmatch(r"P(\d+)/s\d+/b(\d+)", key)
                    if m:
                        verdicts.setdefault((int(m[1]) - 1, int(m[2]) - 1), []).append(value)
        for part, n in enumerate(v["found"]["bars"], 1):
            for bar in range(1, n + 1):
                row = bar_rows.get((part, bar))
                key = (part - 1, bar - 1)
                if not row or not row.get("shown", True) or row.get("fixed"):
                    continue
                notes = sounding.get(key, [])
                rows.append({"source": family(case), "case": case, "part": part, "bar": bar,
                             "right": int((part, bar) not in wrong),
                             "notes": max(len(notes), int((part, bar) in wrong)),
                             "features": risk.features(notes, verdicts.get(key, []),
                                                       fill.get(key, False), dict(row, shape=shape.get(key)))})
    with open(out, "w", encoding="utf-8") as f:
        json.dump(rows, f, indent=0, sort_keys=True)
        f.write("\n")
    by = {}
    for r in rows:
        c = by.setdefault(r["source"], [0, 0])
        c[0] += 1
        c[1] += not r["right"]
    for s in sorted(by):
        print(f"{s:28} {by[s][0]:5} bars, {by[s][1]:3} wrong")


if __name__ == "__main__":
    main()
