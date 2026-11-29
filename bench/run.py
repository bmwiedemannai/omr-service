#!/usr/bin/env python3
"""Run an engine over the bench cases and record how close it gets.

usage: bench/run.py [--engine homr] [--root DIR] [--force] [CASE ...]

Reads bench/cases.json. Engine output goes to bench/out/<engine>@<version>/<case>/
(not kept in git); the comparison goes to bench/results/<engine>@<version>.json and
.md (kept in git, so a change in the numbers shows in a diff). The result files hold
no times or host names; run times are only printed.

Some cases read a generated image (a clean page degraded like a phone photo or a poor
scan). Those lie in bench/out/data/; a missing one is made with bench/make_cases.py,
which needs OpenCV (ROOT/work/venv/bin/python has it).

Engines:
  homr     the homr checkout in ROOT/homr, run with ROOT/work/venv/bin/python,
           one page at a time (HOMR_SRC and BENCH_PYTHON override the two paths)
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
from omrpipe import compare  # noqa: E402
sys.path.insert(0, HERE)
import make_cases  # noqa: E402

DIFFERENCES_SHOWN = 12     # per case in the .md; the .json has all

THREADS = "4"      # per engine process; the bench runs one process at a time


def git_version(src):
    def git(*args):
        return subprocess.run(["git", "-C", src, *args], capture_output=True, text=True).stdout.strip()
    rev = git("rev-parse", "--short=10", "HEAD") or "unknown"
    return rev + ("+dirty" if git("status", "--porcelain", "--untracked-files=no") else "")


def engine_homr(root):
    src = os.environ.get("HOMR_SRC", os.path.join(root, "homr"))
    py = os.environ.get("BENCH_PYTHON", os.path.join(root, "work", "venv", "bin", "python"))
    boot = f"import sys; sys.path.insert(0, {src!r}); from homr.main import main; main()"

    def run(image, outdir):
        """Returns the MusicXML path. homr writes next to its input, so the page is
        copied into outdir first."""
        page = os.path.join(outdir, "page" + os.path.splitext(image)[1].lower())
        shutil.copyfile(image, page)
        with open(os.path.join(outdir, "engine.log"), "wb") as log:
            subprocess.run([py, "-I", "-c", boot, "--no-title", "--write-staff-positions", page],
                           cwd=outdir, stdout=log, stderr=subprocess.STDOUT, check=True)
        return os.path.join(outdir, "page.musicxml")
    return f"homr@{git_version(src)}", run


ENGINES = {"homr": engine_homr}


def check_expect(found, expect):
    """{field: [expected, found, ok]} for the printed facts of the page."""
    out = {}
    for key, want in sorted(expect.items()):
        if key == "bars":
            got = sorted(set(found["bars"]))
            out[key] = [want, got, got == [want]]
        elif key == "systems":
            got = sorted(set(found["systems"]))
            out[key] = [want, got, got == [want]]
        elif key in ("key", "time"):
            out[key] = [want, found[key], found[key] == [want]]
        elif key in ("staves", "clefs"):
            out[key] = [want, found[key], found[key] == want]
        else:
            out[key] = [want, None, None]          # not measured yet (e.g. pieces)
    return out


def compare_truth(truth, root, xml):
    """The comparison a case's "truth" asks for."""
    path = make_cases.resolve(root, truth["file"])
    kind = truth.get("kind", "ly")
    if kind == "ly":
        return compare.compare(path, truth["staves"], xml)
    if kind == "musicxml":
        return compare.compare_musicxml(path, xml, truth.get("staves"))
    raise ValueError(f"truth of unknown kind {kind!r}")


def markdown(engine, results):
    mark = {True: "ok", False: "**wrong**", None: "not measured"}
    lines = [f"# Bench: {engine}", "",
             "Printed facts of each page against what the engine found, and for pages with a",
             "truth (a hand-made transcription or a notation file) the notes that match it",
             "(pitch and place in the bar; in brackets: also the duration; for a notation",
             "file also the notes whose pitch is in the right bar at any place, because one",
             "wrong duration moves all that follows in its bar).", "",
             "| case | bars | staves | systems | key | time | clefs | pieces | noteheads right | voice-line notes right |",
             "|---|---|---|---|---|---|---|---|---|---|"]
    for r in results:
        if "error" in r:
            lines.append(f"| {r['name']} | engine failed: {r['error']} |||||||||")
            continue
        e = r["expect"]

        def cell(k):
            if k not in e:
                return ""
            want, got, ok = e[k]
            return mark[ok] if ok in (True, None) else f"**{got}**, printed {want}"
        notes = lines_ = ""
        if "truth" in r:
            t = r["truth"]
            notes = (f"{t['right']} of {t['noteheads_truth']} ({t['right_with_duration']}), "
                     f"{t['noteheads_read']} read")
            if "right_pitch" in t:
                notes += f", {t['right_pitch']} by pitch"
            alone = [f"{s['staff']} (only in the {s['only_in']})" for s in t["staves"]
                     if "only_in" in s]
            if alone:
                notes += f"; **staves do not fit**: {', '.join(alone)}"
            if "line_notes_truth" in t:
                lines_ = f"{t['line_notes_right']} of {t['line_notes_truth']}"
        lines.append(f"| {r['name']} | {cell('bars')} | {cell('staves')} | {cell('systems')} | "
                     f"{cell('key')} | {cell('time')} | {cell('clefs')} | {cell('pieces')} | "
                     f"{notes} | {lines_} |")
    for r in results:
        t = r.get("truth")
        for s in t["staves"] if t else []:
            if "octave" in s:
                lines += ["", f"## {r['name']}: staff {s['staff']} read in another octave", "",
                          f"- {s['octave']['right']} of {s['noteheads_truth']} noteheads are right "
                          f"when the reading is moved by {s['octave']['shift']:+d} semitones, "
                          f"{s['right']} as read"]
        if t and not t.get("staves_fit", True):
            lines += ["", f"## {r['name']}: the staves do not fit", "",
                      f"- the truth has {t['staves_truth']}"
                      + (f" (the printed staves {t['staves_compared']})"
                         if "staves_compared" in t else "")
                      + f", the reading {t['staves_read']}; the note counts say little, "
                      "and the bars are not listed"]
        elif t and t["differences"]:
            lines += ["", f"## {r['name']}: bars that differ from the truth", ""]
            for d in t["differences"][:DIFFERENCES_SHOWN]:
                lines.append(f"- staff {d['staff']}, bar {d['bar']}: missing {d['missing']}, "
                             f"extra {d['extra']}")
            if len(t["differences"]) > DIFFERENCES_SHOWN:
                lines.append(f"- and {len(t['differences']) - DIFFERENCES_SHOWN} more bars")
        if "found" in r and r["found"]["unusual_barlines"]:
            lines += ["", f"## {r['name']}: barlines other than plain ones before the last bar", "",
                      f"- {r['found']['unusual_barlines']}"]
    return "\n".join(lines) + "\n"


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("cases", nargs="*", help="case names (default: all)")
    ap.add_argument("--engine", default="homr", choices=sorted(ENGINES))
    ap.add_argument("--root", default=os.path.dirname(os.path.dirname(HERE)),
                    help="the directory that holds the engine checkouts and the test material")
    ap.add_argument("--force", action="store_true", help="read again even if output exists")
    a = ap.parse_args()
    root = os.path.abspath(a.root)
    engine, run = ENGINES[a.engine](root)
    cases = make_cases.load_cases()
    if a.cases:
        unknown = set(a.cases) - {c["name"] for c in cases}
        if unknown:
            sys.exit(f"unknown case(s): {', '.join(sorted(unknown))}")
        cases = [c for c in cases if c["name"] in a.cases]
    env = os.environ
    for var in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
        env.setdefault(var, THREADS)
    results = []
    for c in cases:
        outdir = os.path.join(HERE, "out", engine, c["name"])
        os.makedirs(outdir, exist_ok=True)
        xml = os.path.join(outdir, "page.musicxml")
        r = {"name": c["name"]}
        if a.force or not os.path.exists(xml):
            env["HOME"] = os.path.join(HERE, "out", ".home")     # keep engine caches out of ~
            os.makedirs(env["HOME"], exist_ok=True)
            t0 = time.time()
            try:
                image = make_cases.resolve(root, c["images"][0])
                if "make" in c:
                    image = make_cases.make_image(c, root)     # only if it is missing
                xml = run(image, outdir)
            except (subprocess.CalledProcessError, OSError) as e:
                r["error"] = type(e).__name__
                results.append(r)
                print(f"{c['name']}: engine failed, see {outdir}/engine.log", file=sys.stderr)
                continue
            print(f"{c['name']}: read in {time.time() - t0:.0f} s", file=sys.stderr)
        r["found"] = compare.describe(xml)
        r["expect"] = check_expect(r["found"], c.get("expect", {}))
        if "truth" in c:
            r["truth"] = compare_truth(c["truth"], root, xml)
        results.append(r)
    # only a full run of a committed engine version replaces the recorded numbers:
    # "+dirty" names no version anyone could run again
    if not a.cases and not engine.endswith("+dirty"):
        os.makedirs(os.path.join(HERE, "results"), exist_ok=True)
        base = os.path.join(HERE, "results", engine)
        with open(base + ".json", "w", encoding="utf-8") as f:
            json.dump({"engine": engine, "results": results}, f, indent=1, sort_keys=True,
                      ensure_ascii=False)
            f.write("\n")
        with open(base + ".md", "w", encoding="utf-8") as f:
            f.write(markdown(engine, results))
        print(f"wrote {base}.md and .json", file=sys.stderr)
    sys.stdout.write(markdown(engine, results))


if __name__ == "__main__":
    main()
