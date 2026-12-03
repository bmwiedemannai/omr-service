"""scans: choose the better scan of a work at onboarding (N1).

usage: omrpipe scans NAME=SOURCE [NAME=SOURCE ...] --out DIR [--pages 12] [--seed 1]
                     [--range NAME=FIRST-LAST] [--config CONF] [--dpi 300]
       omrpipe scans --rank DIR                  the ranking again from what DIR holds

SOURCE is a local PDF or imslp:FILE, an IMSLP file name that bin/imslp-download fetches
(one file at a time, into DIR/NAME/; only public-domain files: the caller checks the
copyright with `imslp-download --list WORK_PAGE` first; Ricordi, Taize and other
non-public-domain prints stay local or on the farm).

For every scan a seeded sample of its pages is read the way the service reads an upload:
the pages are taken in a fixed pseudo-random order (seed and scan name) and a page goes
into the sample only where a cheap look at it finds staffs (the music test below: title
pages, text and blank pages are skipped), until --pages pages. They become one job,
DIR/NAME/job, read with the engines of the service's configuration (homr and the map
reader on the farm or locally; the checker only with --checker), assembled and reviewed; no manifest is needed
(and none is used, so the numbers are those of a first look, not of the final reading).
The variant stage does not run (it would read the doubtful systems again).

Measured per scan, over the sample's part-bars with notes: the marked share (risk from
MARK_RISK on), homr = map reader agreement (bars where the reader has a word), pages not
read (homr gave nothing) - each with a 95 % interval. Scans are ranked by marked share
(lower first), ties by agreement; the reason says by how much and whether the agreement
says the same. Stability: the ranking from the first k sample pages of every scan, for
k = 1..pages; "stable from k" is the smallest k after which the first choice no longer
changes, and the page bootstrap gives how often the first choice stays first.

Writes DIR/NAME/sample.json (the pages looked at and why each was taken or skipped),
DIR/NAME/pages.json (per page: part-bars with notes, marked, reader words, agreeing) and
DIR/ranking.json; prints the ranking with its reasons. Deterministic: the same files,
seed and engines give the same bytes.
"""
import glob
import json
import os
import random
import shutil
import subprocess
import sys
import threading

from .editions import wilson
from .risk import MARK_RISK

HOMR_OPTIONS = ["--write-layout", "--octave-clefs", "--repair-tuplets", "--output-barline-checks",
                "--gpu", "no"]
LOOK_DPI = 100                  # the music test looks at a small rendering
LOOK_MIN_PX, READ_MIN_PX = 600, 2000   # but never narrower than this (tiny page sizes in points)
STAFF_ROW_DARK = 0.25           # a row of a staff line: this share of the inked width is dark
MIN_LINES = 30                  # six staffs of five lines (title pages with a few rules stay out)
BOOT = 1000
HERE = os.path.dirname(os.path.abspath(__file__))
IMSLP = os.path.normpath(os.path.join(HERE, "..", "bin", "imslp-download"))


# ---------------------------------------------------------------- pages

def pdf_pages(pdf):
    out = subprocess.run(["pdfinfo", pdf], capture_output=True, text=True, check=True).stdout
    for line in out.splitlines():
        if line.startswith("Pages:"):
            return int(line.split()[1])
    raise ValueError(f"{pdf}: no page count")


def page_width_pt(pdf, page):
    out = subprocess.run(["pdfinfo", "-f", str(page), "-l", str(page), pdf], capture_output=True,
                         text=True, check=True).stdout
    for line in out.splitlines():
        if line.startswith("Page") and "size:" in line:
            return float(line.split("size:")[1].split()[0])
    return None


def dpi_for(pdf, page, dpi, min_px):
    """dpi, raised where the page is so small in points that dpi gives fewer than min_px
    pixels across (an Internet Archive scan of 171 pt width: 712 px at 300 dpi, where its
    images have 950 px; N7). Pages of ordinary size keep dpi."""
    w = page_width_pt(pdf, page)
    if w and w * dpi / 72 < min_px:
        return int(-(-min_px * 72 // w))
    return dpi


def render(pdf, page, dpi, dst_stem, min_px=0):
    """One PDF page as a grey PNG dst_stem.png (at least min_px wide, see dpi_for)."""
    if min_px:
        dpi = dpi_for(pdf, page, dpi, min_px)
    subprocess.run(["pdftoppm", "-r", str(dpi), "-gray", "-png", "-singlefile", "-f", str(page), "-l",
                    str(page), pdf, dst_stem], check=True, capture_output=True)
    return dst_stem + ".png"


def staff_lines(gray):
    """Rows that look like staff lines in a 2-D grey array (0 = black): the number of line
    groups (runs of dark rows) whose darkness spans STAFF_ROW_DARK of the inked width."""
    import numpy as np
    ink = gray < 160
    cols = np.where(ink.any(axis=0))[0]
    if len(cols) < 10:
        return 0
    width = cols[-1] - cols[0] + 1
    dark = ink.sum(axis=1) / width >= STAFF_ROW_DARK
    lines, prev = 0, False
    for d in dark:
        if d and not prev:
            lines += 1
        prev = bool(d)
    return lines


def music_test(png):
    """(is music, staff lines found) of a page rendering."""
    import numpy as np
    from PIL import Image
    with Image.open(png) as im:
        g = np.asarray(im.convert("L"))
    n = staff_lines(g)
    return n >= MIN_LINES, n


def page_order(npages, seed, name, first=1, last=None):
    """The pages first..last in a fixed pseudo-random order (seed and scan name)."""
    pages = list(range(first, (last or npages) + 1))
    random.Random(f"{seed}:{name}").shuffle(pages)
    return pages


def sample_pages(pdf, name, k, seed, work_dir, first=1, last=None):
    """The first k pages of the order that pass the music test: [(page, lines)], and the
    log of every page looked at."""
    look = os.path.join(work_dir, "look")
    os.makedirs(look, exist_ok=True)
    taken, log = [], []
    for p in page_order(pdf_pages(pdf), seed, name, first, last):
        png = render(pdf, p, LOOK_DPI, os.path.join(look, f"pdf-{p:04d}"), LOOK_MIN_PX)
        ok, n = music_test(png)
        log.append({"page": p, "staff_lines": n, "taken": ok})
        if ok:
            taken.append(p)
            if len(taken) >= k:
                break
    return taken, log


# ---------------------------------------------------------------- reading a sample

def fetch(source, work_dir):
    """A local PDF, or imslp:FILE through bin/imslp-download into work_dir."""
    if not source.startswith("imslp:"):
        return os.path.abspath(source)
    name = source[len("imslp:"):]
    os.makedirs(work_dir, exist_ok=True)
    subprocess.run([sys.executable, "-I", IMSLP, "-o", work_dir, name], check=True)
    hits = sorted(glob.glob(os.path.join(work_dir, "IMSLP-*" + os.path.basename(name).split(":")[-1])))
    if not hits:
        raise FileNotFoundError(f"imslp-download left no file for {name} in {work_dir}")
    return hits[0]


def read_sample(cfg, job, pdf, pages, dpi, log=print, checker_too=False):
    """The sample pages as one job of the service: ingest, homr, assemble, (checker,) map
    reader, review (engines as configured; a missing engine is skipped). The checker is
    left out unless asked for: it costs ~180 core-s per page (3x homr + reader) and the
    ranking does not need it (N1 log note)."""
    from omrsvc import runner
    cancel = threading.Event()
    for d in ("in", "page", "log", "farm"):
        os.makedirs(os.path.join(job, d), exist_ok=True)

    def stage(name, engine, args, items, creates):
        if engine not in cfg.engines:
            log(f"{job}: no engine {engine}, {name} skipped")
            return {i: "no engine" for i in items}
        errors = runner.run_stage(cfg, job, runner.Stage(name, engine, args, items, creates), cancel)
        for item, err in sorted(errors.items()):
            log(f"{job}: {name} {item}: {err}")
        return errors
    ups = []
    for n, p in enumerate(pages, 1):
        dst = os.path.join(job, "in", f"p{n:03d}-t1")
        if not os.path.exists(dst + ".png"):
            render(pdf, p, dpi, dst, READ_MIN_PX)
        ups.append(f"in/p{n:03d}-t1.png")
    stage("ingest", "omrpipe", ["ingest", "{}", "page/{stem}.png"], ups, ["page/{stem}.png"])
    imgs = sorted(os.path.relpath(x, job) for x in glob.glob(os.path.join(job, "page", "p[0-9][0-9][0-9]-t1.png")))
    stage("read", "homr", ["--no-title"] + HOMR_OPTIONS + ["{}"], imgs,
          ["page/{stem}.musicxml", "page/{stem}.layout.json"])
    spec = {"language": "none", "layout": "asis", "pages": [], "problems": [], "variant_stage": {"ran": False}}
    for n, up in enumerate(ups, 1):
        stem = f"p{n:03d}-t1"
        take = {"take": 1, "upload": up, "image": f"page/{stem}.png"}
        if os.path.exists(os.path.join(job, "page", stem + ".musicxml")):
            take["reading"], take["layout"] = f"page/{stem}.musicxml", f"page/{stem}.layout.json"
        else:
            spec["problems"].append({"code": "engine.failed", "page": n, "take": 1,
                                     "detail": "homr could not read this take"})
        spec["pages"].append({"page": n, "takes": [take]})
    with open(os.path.join(job, "job.json"), "w", encoding="utf-8") as f:
        json.dump(spec, f, indent=1, sort_keys=True)
        f.write("\n")
    if not any("reading" in p["takes"][0] for p in spec["pages"]):
        return 1
    shutil.rmtree(os.path.join(job, "out"), ignore_errors=True)
    os.makedirs(os.path.join(job, "out"))
    from . import checker, reader as map_reader
    if stage("assemble", "omrpipe", ["assemble", "--job", "{dir}"], ["job.json"], ["out/score.musicxml"]):
        return 1
    if checker_too:
        stage("check", "e11-check", checker.task_args(job, cfg.threads), ["out/manifest.json"],
              ["out/check.json"])
    stage("reader", "e11-reader", map_reader.task_args(job, cfg.threads), ["out/manifest.json"],
          ["out/reader.json"])
    if stage("review", "omrpipe", ["review", "--job", "{dir}"], ["job.json"], ["out/review.json"]):
        return 1
    return 0


def page_counts(job):
    """Per job page: part-bars with notes, marked, reader words, agreeing; pages without
    a reading are {"read": False}."""
    from . import musicxml
    from .risk import load_reader
    with open(os.path.join(job, "job.json"), encoding="utf-8") as f:
        spec = json.load(f)
    out = {p["page"]: {"read": "reading" in p["takes"][0], "bars": 0, "marked": 0, "words": 0, "agree": 0}
           for p in spec["pages"]}
    od = os.path.join(job, "out")
    if not os.path.exists(os.path.join(od, "review.json")):
        for v in out.values():
            v["read"] = False
        return out
    with open(os.path.join(od, "bars.json"), encoding="utf-8") as f:
        rows = {(r["part"], r["bar"]): r for r in json.load(f)["bars"]}
    with open(os.path.join(od, "review.json"), encoding="utf-8") as f:
        risk = {}
        for it in json.load(f)["items"]:
            if it["kind"] == "bar" and it.get("part") and it.get("bar"):
                k = (int(it["part"][1:]), it["bar"])
                risk[k] = max(risk.get(k, 0), it.get("risk") or 0)
    score = musicxml.read(os.path.join(od, "score.musicxml"))
    noted = {(n.part + 1, n.bar + 1) for n in score.notes if n.midi is not None and not n.grace}
    reader = load_reader(od)
    for k in sorted(noted):
        row = rows.get(k)
        if not row or not row.get("shown", True) or row.get("page") not in out:
            continue
        c = out[row["page"]]
        c["bars"] += 1
        c["marked"] += risk.get(k, 0) >= MARK_RISK
        r = reader.get(k)
        if r is not None:
            c["words"] += 1
            c["agree"] += bool(r.get("agrees"))
    return out


# ---------------------------------------------------------------- the ranking

def totals(pages):
    t = {"pages": len(pages), "read": 0, "bars": 0, "marked": 0, "words": 0, "agree": 0}
    for c in pages:
        t["read"] += c["read"]
        for k in ("bars", "marked", "words", "agree"):
            t[k] += c[k]
    t["marked_share"] = [round(t["marked"] / max(t["bars"], 1), 4)] + wilson(t["marked"], t["bars"])
    t["agreement"] = [round(t["agree"] / max(t["words"], 1), 4)] + wilson(t["agree"], t["words"])
    t["not_read"] = [t["pages"] - t["read"]] + wilson(t["pages"] - t["read"], t["pages"])
    return t


def order(tot):
    """Scan names, best first: lower marked share, then higher agreement, then name.
    A scan with no bar read goes last."""
    return sorted(tot, key=lambda n: (tot[n]["bars"] == 0, tot[n]["marked_share"][0],
                                      -tot[n]["agreement"][0], n))


def reason(tot, ranked):
    best = ranked[0]
    b = tot[best]
    words = [f"{best}: {100 * b['marked_share'][0]:.1f} % of {b['bars']} part-bars marked "
             f"[{100 * b['marked_share'][1]:.1f}-{100 * b['marked_share'][2]:.1f}], homr = reader "
             f"{100 * b['agreement'][0]:.1f} %, {b['not_read'][0]} of {b['pages']} pages not read"]
    for n in ranked[1:]:
        o = tot[n]
        agrees_too = o["agreement"][0] <= b["agreement"][0]
        words.append(f"before {n} ({100 * o['marked_share'][0]:.1f} % marked "
                     f"[{100 * o['marked_share'][1]:.1f}-{100 * o['marked_share'][2]:.1f}], agreement "
                     f"{100 * o['agreement'][0]:.1f} %, {o['not_read'][0]} of {o['pages']} not read"
                     f"{'' if agrees_too else '; its agreement is higher'})")
    return "; ".join(words)


def stability(per_scan, seed=1):
    """First choice by the first k pages of every scan; smallest k from which it stays;
    and the share of page-bootstrap draws (all pages) in which the first choice is first."""
    names = sorted(per_scan)
    kmax = max(len(v) for v in per_scan.values())
    firsts = []
    for k in range(1, kmax + 1):
        tot = {n: totals(per_scan[n][:k]) for n in names}
        firsts.append(order(tot)[0])
    final = firsts[-1]
    stable = kmax
    for k in range(kmax, 0, -1):
        if firsts[k - 1] != final:
            break
        stable = k
    rng = random.Random(seed)
    same = 0
    for _ in range(BOOT):
        tot = {}
        for n in names:
            pg = per_scan[n]
            tot[n] = totals([pg[rng.randrange(len(pg))] for _ in pg]) if pg else totals([])
        same += order(tot)[0] == final
    return {"first_by_k": firsts, "stable_from": stable, "boot_first": round(same / BOOT, 3)}


def rank(out_dir, names=None):
    names = names or sorted(d for d in os.listdir(out_dir) if os.path.exists(os.path.join(out_dir, d, "pages.json")))
    per_scan = {}
    for n in names:
        with open(os.path.join(out_dir, n, "pages.json"), encoding="utf-8") as f:
            per_scan[n] = json.load(f)["pages"]
    tot = {n: totals(v) for n, v in per_scan.items()}
    ranked = order(tot)
    res = {"ranking": ranked, "totals": tot, "reason": reason(tot, ranked), "stability": stability(per_scan)}
    with open(os.path.join(out_dir, "ranking.json"), "w", encoding="utf-8") as f:
        json.dump(res, f, indent=1, sort_keys=True)
        f.write("\n")
    return res


def onboard(cfg, name, source, out_dir, k, seed, dpi, first=1, last=None, log=print, checker_too=False):
    wd = os.path.join(os.path.abspath(out_dir), name)
    pdf = fetch(source, wd)
    pages, looked = sample_pages(pdf, name, k, seed, wd, first, last)
    with open(os.path.join(wd, "sample.json"), "w", encoding="utf-8") as f:
        json.dump({"source": source if source.startswith("imslp:") else os.path.basename(pdf),
                   "seed": seed, "pages": pages, "looked": looked}, f, indent=1, sort_keys=True)
        f.write("\n")
    job = os.path.join(wd, "job")
    read_sample(cfg, job, pdf, pages, dpi, log, checker_too)
    counts = page_counts(job)
    rows = [dict(counts[n], pdf_page=p) for n, p in enumerate(pages, 1)]
    with open(os.path.join(wd, "pages.json"), "w", encoding="utf-8") as f:
        json.dump({"pages": rows}, f, indent=1, sort_keys=True)
        f.write("\n")
    return rows


def main(a):
    if a.rank:
        res = rank(a.rank)
    else:
        from omrsvc import config as svc_config
        path = a.config or os.path.expanduser(os.environ.get(
            "OMR_SERVICE_CONF", "~/.config/omr-service/omr-service.conf"))
        cfg = svc_config.Config(path, need_users=False)
        ranges = {}
        for r in a.range or []:
            n, span = r.split("=", 1)
            lo, hi = span.split("-")
            ranges[n] = (int(lo), int(hi))
        scans = [s.split("=", 1) for s in a.scans]
        errors = {}

        def one(name, src):
            try:
                onboard(cfg, name, src, a.out, a.pages, a.seed, a.dpi, *ranges.get(name, (1, None)),
                        log=lambda m: print(m, file=sys.stderr), checker_too=a.checker)
            except Exception as e:          # one scan failing leaves the others' ranking
                errors[name] = f"{type(e).__name__}: {e}"
        threads = [threading.Thread(target=one, args=(n, s)) for n, s in scans]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        for n, e in sorted(errors.items()):
            print(f"{n}: {e}", file=sys.stderr)
        res = rank(a.out, [n for n, _s in scans if n not in errors])
    print("ranking: " + " > ".join(res["ranking"]))
    print(res["reason"])
    st = res["stability"]
    print(f"first choice stable from {st['stable_from']} sample pages per scan; "
          f"first in {100 * st['boot_first']:.0f} % of page-bootstrap draws")
    return 0
