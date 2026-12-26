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
from omrpipe import checker, compare  # noqa: E402
from omrpipe.ingest import sniff  # noqa: E402
from omrpipe.risk import MARK_RISK  # noqa: E402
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

    def run(image, outdir, case):
        """Returns the MusicXML path. homr writes next to its input, so the page is
        copied into outdir first."""
        page = os.path.join(outdir, "page" + os.path.splitext(image)[1].lower())
        shutil.copyfile(image, page)
        with open(os.path.join(outdir, "engine.log"), "wb") as log:
            subprocess.run([py, "-I", "-c", boot, "--no-title", "--write-staff-positions", "--gpu", "no", page],
                           cwd=outdir, stdout=log, stderr=subprocess.STDOUT, check=True)
        return os.path.join(outdir, "page.musicxml")
    return f"homr@{git_version(src)}", run


HOMR_OPTIONS = ["--write-layout", "--octave-clefs", "--repair-tuplets", "--output-barline-checks",
                "--gpu", "no"]   # as omrsvc/jobs.py


def engine_pipeline(root):
    """homr with its layout file, then the stages of omr-service that need no service:
    ingest, assemble, the checker, the map reader, review. What the service would return
    for a one-page job."""
    src = os.environ.get("HOMR_SRC", os.path.join(root, "homr-omr-service"))
    py = os.environ.get("BENCH_PYTHON", os.path.join(root, "work", "venv", "bin", "python"))
    boot = f"import sys; sys.path.insert(0, {src!r}); from homr.main import main; main()"
    omrpipe = [py, "-I", os.path.join(os.path.dirname(HERE), "bin", "omrpipe")]
    # the second reader, if it can run here: Audiveris needs Java 25
    java = os.environ.get("BENCH_JAVA_HOME", "/usr/lib64/jvm/java-25-openjdk-25")
    binary = os.environ.get("AUDIVERIS", os.path.join(
        root, "audiveris", "app", "build", "install", "app", "bin", "Audiveris"))
    audiveris = ["env", f"JAVA_HOME={java}", binary, "-batch"] \
        if os.path.exists(binary) and os.path.isdir(java) and os.environ.get("BENCH_SECOND", "1") == "1" else None
    e11 = os.environ.get("E11_CHECK", os.path.join(
        root, "partitur", "BWV248", "gemeinfrei", "scripts", "e11_homr_check.py"))
    # the map reader (omrpipe reader: partitur's e11c_jobread.py, OMRPIPE_READER overrides)
    reader_script = os.environ.get("OMRPIPE_READER", os.path.join(
        root, "partitur", "BWV248", "gemeinfrei", "scripts", "e11c_jobread.py"))
    reader = os.path.exists(reader_script) and os.environ.get("BENCH_READER", "1") == "1"

    def run(image, outdir, case):
        os.makedirs(os.path.join(outdir, "page"), exist_ok=True)
        with open(os.path.join(outdir, "engine.log"), "wb") as log:
            def step(cmd):
                subprocess.run(cmd, cwd=outdir, stdout=log, stderr=subprocess.STDOUT, check=True)
            step(omrpipe + ["ingest", image, "page/p001-t1.png"])
            step([py, "-I", "-c", boot, "--no-title"] + HOMR_OPTIONS + ["page/p001-t1.png"])
            more = []                                  # further photos of the same page
            for n, other in enumerate(case["images"][1:], 2):
                step(omrpipe + ["ingest", make_cases.resolve(root, other), f"page/p001-t{n}.png"])
                step([py, "-I", "-c", boot, "--no-title"] + HOMR_OPTIONS + [f"page/p001-t{n}.png"])
                more.append({"take": n, "image": f"page/p001-t{n}.png",
                             "reading": f"page/p001-t{n}.musicxml",
                             "layout": f"page/p001-t{n}.layout.json"})
            step(omrpipe + ["text", "page/p001-t1.png", "--lang", case.get("language", "deu")])
            second = []
            if audiveris:
                try:
                    step(audiveris + ["-export", "-save", "-output", "aud", "--", "page/p001-t1.png"])
                except subprocess.CalledProcessError:
                    pass                               # no second reading: the result says so
                second = sorted("aud/" + f for f in (os.listdir(os.path.join(outdir, "aud"))
                                                     if os.path.isdir(os.path.join(outdir, "aud")) else [])
                                if f.endswith(".mxl"))
            with open(image, "rb") as f:            # a phone's JPEG: the checker's photo mode
                kind = "photo" if sniff(f.read(16)) == "jpeg" else "scan"
            job = {"title": "", "layout": case.get("layout", "asis"), "part_names": [], "input": kind,
                   "pages": [{"page": 1, "takes": [{
                       "take": 1, "image": "page/p001-t1.png", "reading": "page/p001-t1.musicxml",
                       "layout": "page/p001-t1.layout.json", "text": "page/p001-t1.text.json",
                       **({"second": second, "second_engine": "Audiveris"} if second else {})}]
                       + more}]}
            with open(os.path.join(outdir, "job.json"), "w", encoding="utf-8") as f:
                json.dump(job, f, indent=1, sort_keys=True)
            shutil.rmtree(os.path.join(outdir, "out"), ignore_errors=True)
            step(omrpipe + ["assemble", "--job", "."])
            if os.path.exists(e11):
                step([py, "-I", e11] + [a.replace("{}", "out/manifest.json")
                                         for a in checker.task_args(outdir, THREADS)])
            if reader:
                step(omrpipe + ["reader", "--job", ".", "--threads", THREADS])
            step(omrpipe + ["review", "--job", "."])
        shutil.copyfile(os.path.join(outdir, "out", "score.musicxml"),
                        os.path.join(outdir, "page.musicxml"))
        return os.path.join(outdir, "page.musicxml")
    here = git_version(os.path.dirname(HERE))
    homr = git_version(src)
    checker_rev = git_version(os.path.dirname(e11)) if os.path.exists(e11) else "none"
    rdr = git_version(os.path.dirname(reader_script)) if reader else ""
    dirty = "+dirty" if "+dirty" in here + homr + checker_rev + rdr else ""
    clean = lambda v: v.replace("+dirty", "")
    aud = ("-aud@" + clean(git_version(os.path.join(root, "audiveris")))) if audiveris else ""
    rdr = f"-rdr@{clean(rdr)}" if reader else ""
    return f"pipeline@{clean(here)}-homr@{clean(homr)}-e11@{clean(checker_rev)}{aud}{rdr}{dirty}", run


def lyrics_summary(case, root, xml):
    """How well the lyrics of the result match a hand-made file: letters and words as
    bench/lyrics.py measures them, and the syllables that sit on the right note of the
    voice the lyrics belong to."""
    import re
    from fractions import Fraction

    sys.path.insert(0, HERE)
    import lyrics as measure_lyrics
    from omrpipe import lytruth, musicxml
    spec = case["lyrics"]
    path = os.path.join(root, spec["file"])
    with open(path, encoding="utf-8") as f:
        text = f.read()
    truth = measure_lyrics.truth_verses(text)
    read = musicxml.read_lyrics(xml)
    result = measure_lyrics.measure(truth, {"verses": {n: [musicxml.lyric_text(s)]
                                                       for n, s in read.items()}, "unassigned": []})
    out = {"letters": result["letters"], "words": result["words"],
           "verses": sorted(read)}
    voices, bar = lytruth.voices(path)
    carriers, tied = [], False
    for t, midi, _dur, tie in voices[spec["voice"]]:
        if isinstance(midi, int) and not tied:
            carriers.append((int(t // bar), Fraction(t % bar)))
        tied = tie and isinstance(midi, int)
    fold = lambda s: "".join(c for c in s.lower() if c.isalpha())
    right = total = 0
    blocks = re.findall(r"\\lyricmode\s*\{(.*?)\n\}", text, re.S)
    for block in blocks:
        m = re.search(r'stanza\s*=\s*"(\d+)', block)
        if not m:
            continue
        verse = int(m[1])
        body = re.sub(r'\\set\s+stanza\s*=\s*"[^"]*"', " ", block)
        sylls = [tok for tok in body.split() if tok != "--"]
        got = {(b, o): fold(txt) for p, b, o, txt, _k in read.get(verse, []) if p == spec.get("part", 0)}
        for (b, o), syl in zip(carriers, sylls):
            total += 1
            right += got.get((b, o)) == fold(syl)
    out["syllables"] = {"right": right, "truth": total}
    return out


def review_summary(outdir, result):
    """What the review list of a pipeline run says, and for a case with a truth how
    well the bars that carry a risk match the bars that are wrong."""
    path = os.path.join(outdir, "out", "review.json")
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as f:
        review = json.load(f)
    # with a risk model the risk is a probability and a bar counts from the mark on;
    # without one any sign of doubt counts
    mark = MARK_RISK if review["summary"].get("calibration") == "pooled" else 1e-9
    risky = [i for i in review["items"] if (i.get("risk") or 0) >= mark and i["kind"] == "bar"]
    other = [i for i in review["items"] if (i.get("risk") or 0) < mark
             and any(r["code"] not in ("vote.unverified", "vote.readers_agree", "vote.readers_open", "vote.strong")
                     for r in i["reasons"])]
    out = {"items": len(review["items"]), "with_risk": len(risky),
           "top": [{"part": i.get("part"), "bar": i.get("bar"), "risk": i["risk"],
                    "codes": sorted({r["code"] for r in i["reasons"]}
                                    - {"vote.unverified", "vote.single_reading", "e11.unsure",
                                       "vote.readers_agree", "vote.readers_open", "vote.strong"})}
                   for i in risky[:5]],
           "other": [{"bar": i.get("bar"), "codes": sorted({r["code"] for r in i["reasons"]})}
                     for i in other if not all(r["code"] in ("vote.single_reading", "e11.unsure")
                                               for r in i["reasons"])],
           "confirmed_by_second_reader": review["summary"].get("confirmed_by_second_reader", 0),
           "checked_by_detector": review["summary"].get("checked_by_detector", 0),
           "flagged_by_detector": review["summary"].get("flagged_by_detector", 0)}
    truth = result.get("truth")
    if truth and "differences" in truth and set(result["found"]["staves_per_part"]) == {1}:
        wrong = {(d["staff"], d["bar"]) for d in truth["differences"] if d["bar"]}
        flagged = {(int(i["part"][1:]), i["bar"]) for i in risky if i.get("part")}
        total = sum(result["found"]["bars"])
        out["wrong_bars"] = len(wrong)
        out["wrong_bars_with_risk"] = len(wrong & flagged)
        out["right_bars_with_risk"] = len(flagged - wrong)
        out["right_bars"] = total - len(wrong)
        # what each risk level and each reason is worth: [wrong bars, right bars] that carry it
        by_risk, by_code = {}, {}
        listed = {(int(i["part"][1:]), i["bar"]): i for i in review["items"]
                  if i["kind"] == "bar" and i.get("part")}
        for part, n in enumerate(result["found"]["bars"], 1):
            for bar in range(1, n + 1):
                item = listed.get((part, bar))
                k = 0 if (part, bar) in wrong else 1
                by_risk.setdefault(f"{(item or {}).get('risk') or 0:.1f}", [0, 0])[k] += 1
                for code in sorted({r["code"] for r in (item or {}).get("reasons", [])}):
                    by_code.setdefault(code, [0, 0])[k] += 1
        out["by_risk"], out["by_code"] = by_risk, by_code
    return out


ENGINES = {"homr": engine_homr, "pipeline": engine_pipeline}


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
        ly = r.get("lyrics")
        if ly:
            lines += ["", f"## {r['name']}: lyrics", "",
                      f"- letters {ly['letters']['matched']} of {ly['letters']['truth']} "
                      f"({ly['letters']['percent']} %), words {ly['words']['matched']} of "
                      f"{ly['words']['truth']} ({ly['words']['percent']} %)",
                      f"- syllables on their note: {ly['syllables']['right']} of {ly['syllables']['truth']}"]
        v = r.get("review")
        if v:
            lines += ["", f"## {r['name']}: the double-check list", "",
                      f"- {v['items']} items, {v['with_risk']} bars with a sign of doubt, "
                      f"{v['confirmed_by_second_reader']} part-bars confirmed by the second reader"]
            if "wrong_bars" in v:
                lines.append(f"- of {v['wrong_bars']} wrong staff-bars {v['wrong_bars_with_risk']} "
                             f"carry a sign; so do {v['right_bars_with_risk']} of "
                             f"{v['right_bars']} right ones")
            for i in v["top"]:
                lines.append(f"- {i['part']} bar {i['bar']}: {i['risk']} {i['codes']}")
            for i in v["other"]:
                lines.append(f"- bar {i['bar']}: {i['codes']}")
    lines += worth(results)
    return "\n".join(lines) + "\n"


def worth(results):
    """Over all cases with a truth: how often a bar with a given risk, or a given
    reason, is wrong. This is what the risk numbers are to be fitted on."""
    by_risk, by_code, cases = {}, {}, 0
    for r in results:
        v = r.get("review") or {}
        if "by_risk" not in v:
            continue
        cases += 1
        for src, dst in ((v["by_risk"], by_risk), (v["by_code"], by_code)):
            for key, (bad, good) in src.items():
                entry = dst.setdefault(key, [0, 0])
                entry[0] += bad
                entry[1] += good
    if not by_risk:
        return []
    share = lambda bad, good: f"{100 * bad / (bad + good):.0f} %"
    lines = ["", "## What the signs are worth", "",
             f"Staff-bars of the {cases} cases whose truth can be laid beside the reading bar by bar.", "",
             "| Risk on the list | Bars | Wrong | Share wrong |", "|---|---|---|---|"]
    for key in sorted(by_risk, key=float):
        bad, good = by_risk[key]
        lines.append(f"| {key} | {bad + good} | {bad} | {share(bad, good)} |")
    lines += ["", "| Reason | Bars | Wrong | Share wrong |", "|---|---|---|---|"]
    for key in sorted(by_code, key=lambda k: (-by_code[k][0] / sum(by_code[k]), k)):
        bad, good = by_code[key]
        lines.append(f"| `{key}` | {bad + good} | {bad} | {share(bad, good)} |")
    return lines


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
                xml = run(image, outdir, c)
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
        if "lyrics" in c and a.engine == "pipeline":
            r["lyrics"] = lyrics_summary(c, root, xml)
        summary = review_summary(outdir, r)
        if summary:
            r["review"] = summary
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
