"""variants: the variant stage -- doubtful systems read again from transformed images.

usage: omrpipe variants plan --job DIR [--pre 0.02] [--min-marked N]
       omrpipe variants compare --job DIR

On by default (service: [server] variant_stage, `omrpipe work run`; skipped, with the
reason in job.json "variant_stage" and the review summary, where homr or the map reader is
not configured). Runs after the first review:

- plan: the bars at or above PRE (out/review.json; PRE is set so that nearly every wrong bar
  is among them: 63/67 Ricordi, 115/116 BWV held-out, 34/34 bench at 0.02, with 29/30/23 %
  of the bars; R4TH, log 2 Dec) mark their systems (the homr layout file's staffs, else the
  staff rows of the reading). Per page holding such a system and per variant (HOMR: scaled
  0.85 / 1.15, rotated +-1 degree; READER: 0.85, +1 degree) one image, scaled/rotated about
  the centre (white border); for homr the other systems are painted white first (one homr
  call per page, the page's context kept; kept bars equal the page reading in 99.5 % on
  Ricordi and BWV, system crops only 88-95 %), the map reader gets the whole page. Written to var/h-<name>/<stem>.png (homr) and
  var/r-<name>/<stem>.png with var/r-<name>/manifest.json (all bars of the page, note
  positions moved by the same map, for e11c_jobread.py; only the kept bars' words are used); var/plan.json lists everything.
- the engines read them: homr (service options) on var/h-*/*.png, the map reader on each
  var/r-*/manifest.json (task_args of the job, another manifest and output).
- compare: every homr variant's notes are mapped back onto the page (inverse map of the
  variant; homr's imgpos) and each of its bars goes to the reading's bar whose notes most of
  its notes are nearest to (within one staff space); a bar is the set of (onset, midi,
  duration) of its notes. out/variants.json: per manifest bar id
  {"homr": [words, differing], "reader": [words, differing]}. risk.load_variants reads it;
  the signs hvx.one / hvx.two (one / two or more homr variants differ) and rvx.agrees /
  rvx.differs (share of reader variants) count only with a risk model that has weights for
  them: the second review uses the packaged risk_model.variants.json (the R4TH stage model
  with the R6b fill signs added the offset way; [server] variant_risk_model overrides it);
  risk_model.json has no weights for them.

Pages: --min-marked N (service: [server] variant_min_marked, default 5) reads again only
pages where the first review marks N or more bars (risk >= MARK_RISK); pages with fewer
keep their first-review risks (their bars get no variant words). `omrpipe work run` reads
every page with a bar from PRE on (N = 0). Where no page qualifies the stage does not run.

Deterministic: fixed variants, cv2.warpAffine on uint8, PNG without time chunks, sorted output.
"""
import glob
import json
import math
import os
import shutil
from collections import Counter, defaultdict
from fractions import Fraction

PRE = 0.02
HOMR = (("sc085", 0.85, 0.0), ("sc115", 1.15, 0.0), ("rp10", 1.0, 1.0), ("rm10", 1.0, -1.0))
READER = (("sc085", 0.85, 0.0), ("rp10", 1.0, 1.0))
TOL = 1.0               # staff spaces between a mapped variant note and the reading's note
STEP = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}


def affine(w, h, scale, rot):
    """2x3 map (list of rows): rotate by rot degrees and scale about the centre; the output
    canvas is the scaled page, centred (as cv2.getRotationMatrix2D + a shift)."""
    a = math.radians(rot)
    al, be = scale * math.cos(a), scale * math.sin(a)
    cx, cy = w / 2.0, h / 2.0
    W, H = int(round(w * scale)), int(round(h * scale))
    m = [[al, be, (1 - al) * cx - be * cy + W / 2.0 - cx],
         [-be, al, be * cx + (1 - al) * cy + H / 2.0 - cy]]
    return m, W, H


def apply(m, x, y):
    return m[0][0] * x + m[0][1] * y + m[0][2], m[1][0] * x + m[1][1] * y + m[1][2]


def invert(m):
    a, b, c = m[0]
    d, e, f = m[1]
    det = a * e - b * d
    return [[e / det, -b / det, (b * f - c * e) / det], [-d / det, a / det, (c * d - a * f) / det]]


def bar_key(notes):
    """manifest notes of a bar -> sorted tuple of (onset, midi, dur) (as e11c_jobread.homr_bar);
    ("R",) without notes. Onsets run per voice, a chord note shares the onset before it."""
    cur, last, out = defaultdict(Fraction), {}, []
    for n in notes:
        v, du = n.get("voice") or "1", Fraction(n["dur"])
        if n.get("chord") and v in last:
            on = last[v]
        else:
            on = cur[v]
            cur[v] = on + du
        last[v] = on
        if not n.get("rest") and n.get("step"):
            out.append((on, 12 * (n["octave"] + 1) + STEP[n["step"]] + (n.get("alter") or 0), du))
    return tuple(sorted(set(out))) or ("R",)


def staff_space(bars):
    """The page's staff space from the reading's own notes (pitch steps vs pixels); 20 px
    when there are too few."""
    steps = []
    for b in bars:
        ns = [n for n in b["notes"] if not n.get("rest") and n.get("step") and n.get("y") is not None]
        for p, q in zip(ns, ns[1:]):
            ds = abs((q["octave"] * 7 + "CDEFGAB".index(q["step"])) - (p["octave"] * 7 + "CDEFGAB".index(p["step"])))
            if 1 <= ds <= 4:
                steps.append(abs(q["y"] - p["y"]) / ds * 2)
    steps.sort()
    return steps[len(steps) // 2] if len(steps) >= 5 else 20.0


def systems_of(layout_path, bars):
    """[(x0, y0, x1, y1, space)] per system: the layout file's staffs, else (no layout) every
    staff row of the reading (bars of one staff id; a new row where x jumps back)."""
    try:
        with open(layout_path, encoding="utf-8") as f:
            lay = json.load(f)
    except (OSError, ValueError):
        lay = None
    out = []
    if lay:
        for s in lay.get("systems", []):
            pts = [p for st in s["staffs"] for line in st["lines"] for p in line]
            if pts:
                sp = sorted(st["space"] for st in s["staffs"])[len(s["staffs"]) // 2]
                out.append((min(p[0] for p in pts), min(p[1] for p in pts),
                            max(p[0] for p in pts), max(p[1] for p in pts), float(sp)))
        return out
    sp = staff_space(bars)
    rows = defaultdict(list)
    for b in sorted(bars, key=lambda b: (b["id"].rsplit("/", 1)[0], int(b["id"].rsplit("/b", 1)[1]))):
        pts = [(n["x"], n["y"]) for n in b["notes"] if n.get("x") is not None]
        if not pts:
            continue
        cur = rows[b["id"].rsplit("/", 1)[0]]
        if not cur or min(p[0] for p in pts) < cur[-1][-1][0]:
            cur.append([])
        cur[-1].append((min(p[0] for p in pts), pts))
    for rs in rows.values():
        for r in rs:
            pts = [p for _x, ps in r for p in ps]
            ys = sorted(p[1] for p in pts)
            yc = ys[len(ys) // 2]
            out.append((min(p[0] for p in pts) - 4 * sp, yc - 2 * sp, max(p[0] for p in pts) + 4 * sp,
                        yc + 2 * sp, sp))
    return sorted(out, key=lambda s: (s[1], s[0]))


def in_system(b, box, margin=5.0):
    x0, y0, x1, y1, sp = box
    pts = [(n["x"], n["y"]) for n in b["notes"] if n.get("x") is not None]
    if not pts:
        return False
    xs, ys = sorted(p[0] for p in pts), sorted(p[1] for p in pts)
    x, y = xs[len(xs) // 2], ys[len(ys) // 2]
    return x0 - 2 * sp <= x <= x1 + 2 * sp and y0 - margin * sp <= y <= y1 + margin * sp


def blank(gray, keep, drop):
    """Paint the dropped systems white, never into a kept system's staffs."""
    H = gray.shape[0]
    for (_x0, y0, _x1, y1, sp) in drop:
        ya, yb = int(max(0, y0 - 1.5 * sp)), int(min(H, y1 + 1.5 * sp))
        for (_a, ky0, _b, ky1, ksp) in keep:
            if ya < ky1 + 0.5 * ksp and yb > ky0 - 0.5 * ksp:
                if ya < ky0:
                    yb = min(yb, int(ky0 - 0.5 * ksp))
                else:
                    ya = max(ya, int(ky1 + 0.5 * ksp))
        if yb > ya:
            gray[ya:yb, :] = 255
    return gray


def selected(job_dir, pre, min_marked=0):
    """{page image (relative to the job): set of manifest bar ids} of the bars the first
    review puts at or above pre, on pages where it marks min_marked or more bars."""
    from .risk import MARK_RISK
    out_dir = os.path.join(job_dir, "out")
    with open(os.path.join(out_dir, "review.json"), encoding="utf-8") as f:
        items = json.load(f)["items"]
    with open(os.path.join(job_dir, "job.json"), encoding="utf-8") as f:
        job = json.load(f)
    image = {(p["page"], t["take"]): t["image"] for p in job["pages"] for t in p.get("takes", [])}
    want = defaultdict(set)
    marked = Counter()
    for i in items:
        if i.get("kind") == "bar" and i.get("part") and (i.get("risk") or 0) >= MARK_RISK and i.get("bar"):
            marked[image.get((i.get("page"), i.get("take", 1)))] += 1
    for i in items:
        if i.get("kind") == "bar" and i.get("part") and (i.get("risk") or 0) >= pre and i.get("bar"):
            img = image.get((i.get("page"), i.get("take", 1)))
            if img and marked[img] >= min_marked:
                want[img].add((int(str(i["part"]).lstrip("P")), int(i["bar"])))
    with open(os.path.join(out_dir, "manifest.json"), encoding="utf-8") as f:
        man = json.load(f)
    sel = {}
    for pg in man.get("pages", []) + man.get("empty", []):
        img = os.path.normpath(os.path.join("out", pg["image"])).replace(os.sep, "/")
        ids = set()
        for b in pg["bars"]:
            p, _s, n = b["id"].split("/")
            if (int(p[1:]), int(n[1:])) in want.get(img, ()):
                ids.add(b["id"])
        if ids:
            sel[img] = ids
    return sel, man


def plan(job_dir, pre=PRE, min_marked=0):
    import cv2
    cv2.setNumThreads(1)
    sel, man = selected(job_dir, pre, min_marked)
    var = os.path.join(job_dir, "var")
    shutil.rmtree(var, ignore_errors=True)
    os.makedirs(var)
    pages, rman = [], {name: {"version": man.get("version", 1), "pages": []} for name, _s, _r in READER}
    for pg in man.get("pages", []) + man.get("empty", []):
        img = os.path.normpath(os.path.join("out", pg["image"])).replace(os.sep, "/")
        if img not in sel:
            continue
        stem = os.path.splitext(os.path.basename(img))[0]
        boxes = systems_of(os.path.join(job_dir, os.path.splitext(img)[0] + ".layout.json"), pg["bars"])
        keep = [s for s in boxes if any(in_system(b, s) for b in pg["bars"] if b["id"] in sel[img])]
        drop = [s for s in boxes if s not in keep]
        kept = sorted(b["id"] for b in pg["bars"] if any(in_system(b, s) for s in keep))
        if not keep:
            continue
        gray = cv2.imread(os.path.join(job_dir, img), cv2.IMREAD_GRAYSCALE)
        if gray is None:
            continue
        whole = gray
        gray = blank(gray.copy(), keep, drop)
        H, W = gray.shape
        entry = {"image": img, "systems": len(boxes), "kept": len(keep), "bars": kept, "homr": {}, "reader": {}}
        import numpy as np
        for kind, table in (("homr", HOMR), ("reader", READER)):
            for name, scale, rot in table:
                m, Wd, Hd = affine(W, H, scale, rot)
                d = os.path.join(var, ("h-" if kind == "homr" else "r-") + name)
                os.makedirs(d, exist_ok=True)
                dst = os.path.join(d, stem + ".png")
                interp = cv2.INTER_AREA if scale < 1 and abs(rot) < 1e-9 else cv2.INTER_LINEAR
                # homr reads the page with the other systems painted white (its cost goes with
                # the staffs); the map reader sees the whole page (blanking moved its staff
                # placement on a page with an irregular layout: bench bwv248-46, 4 wrong bars
                # turned to "agrees"), its manifest holds only the kept bars
                src = gray if kind == "homr" else whole
                warped = cv2.warpAffine(src, np.array(m, dtype=np.float64), (Wd, Hd), flags=interp,
                                        borderMode=cv2.BORDER_CONSTANT, borderValue=255)
                cv2.imwrite(dst, warped, [cv2.IMWRITE_PNG_COMPRESSION, 6])
                prefix = os.path.join(job_dir, os.path.splitext(img)[0] + ".prefix.json")
                if kind == "homr" and os.path.exists(prefix):     # `work read` reads with it
                    shutil.copyfile(prefix, os.path.splitext(dst)[0] + ".prefix.json")
                entry[kind][name] = {"image": os.path.relpath(dst, job_dir).replace(os.sep, "/"), "matrix": m}
                if kind == "reader":
                    bars = []
                    # every bar of the page (the reader aligns a staff's bars by content; with
                    # only the kept ones it slid by a system on bench bwv248-46); compare
                    # takes the words of the kept bars only
                    for b in pg["bars"]:
                        nb = json.loads(json.dumps(b))
                        for n in nb["notes"]:
                            if n.get("x") is not None:
                                x, y = apply(m, float(n["x"]), float(n["y"]))
                                n["x"], n["y"] = int(round(x)), int(round(y))
                        bars.append(nb)
                    rman[name]["pages"].append({"image": stem + ".png", "bars": bars})
        pages.append(entry)
    for name, _s, _r in READER:
        d = os.path.join(var, "r-" + name)
        if rman[name]["pages"]:
            _dump(rman[name], os.path.join(d, "manifest.json"))
    _dump({"version": 1, "pre": pre, **({"min_marked": min_marked} if min_marked else {}), "homr": [list(v) for v in HOMR], "reader": [list(v) for v in READER],
           "pages": pages}, os.path.join(var, "plan.json"))
    print(f"variants: {len(pages)} page(s), "
          f"{sum(p['kept'] for p in pages)} of {sum(p['systems'] for p in pages)} systems, "
          f"{sum(len(p['bars']) for p in pages)} bars")
    return 0


def homr_items(job_dir):
    """The variant images homr reads (relative to the job)."""
    try:
        with open(os.path.join(job_dir, "var", "plan.json"), encoding="utf-8") as f:
            pl = json.load(f)
    except (OSError, ValueError):
        return []
    return sorted(v["image"] for p in pl["pages"] for v in p["homr"].values())


def reader_manifests(job_dir):
    return sorted(os.path.relpath(p, job_dir).replace(os.sep, "/")
                  for p in glob.glob(os.path.join(job_dir, "var", "r-*", "manifest.json")))


def reader_task_args(job_dir, threads, manifest):
    """e11c_jobread.py arguments for one reader variant: the job's (reader.task_args: key,
    part clefs, models) with the variant's manifest, output and images."""
    from . import reader as map_reader
    args = map_reader.task_args(job_dir, threads)
    opts, i = [], 0
    while i < len(args):
        if args[i] in ("--manifest", "--out"):
            i += 2
            continue
        if args[i].startswith("--"):
            opts += args[i:i + 2]
            i += 2
            continue
        i += 1                         # the job's page images: not this task's
    d = os.path.dirname(manifest)
    images = sorted(os.path.relpath(p, job_dir).replace(os.sep, "/")
                    for p in glob.glob(os.path.join(job_dir, d, "*.png")))
    return ["--manifest", manifest, "--out", d + "/reader.json"] + opts + images


def _variant_bars(path, matrix):
    """[(key, [(x, y) on the page])] per (section file, part, staff, measure) of a homr reading."""
    from . import musicxml
    stem = os.path.splitext(path)[0]
    files = sorted(glob.glob(stem + ".musicxml") + glob.glob(stem + ".[0-9]*.musicxml"))
    inv = invert(matrix)
    out = []
    for f in files:
        try:
            score = musicxml.read(f)
        except Exception:          # noqa: BLE001 - a broken file is no reading
            continue
        groups = defaultdict(list)
        for n in score.notes:
            if not n.grace:
                groups[(n.part, n.staff, n.bar)].append(n)
        for g in sorted(groups):
            ns = groups[g]
            key = tuple(sorted({(n.onset, n.midi, n.dur) for n in ns if n.midi is not None})) or ("R",)
            out.append((key, [apply(inv, *n.pos) for n in ns if n.pos is not None]))
    return out


def compare_page(bars, vb, sp):
    """{bar id: agrees} for the reading's bars one variant bar went to (by position)."""
    pos = [(n["x"], n["y"], b["id"]) for b in bars for n in b["notes"] if n.get("x") is not None]
    if not pos:
        return {}
    got = defaultdict(list)
    for key, pts in vb:
        votes = Counter()
        for x, y in pts:
            best = min(pos, key=lambda p: (p[0] - x) ** 2 + (p[1] - y) ** 2)
            if math.hypot(best[0] - x, best[1] - y) <= TOL * sp:
                votes[best[2]] += 1
        if votes:
            got[max(sorted(votes), key=lambda k: votes[k])].append(key)
    out = {}
    for b in bars:
        mine = got.get(b["id"])
        if not mine:
            continue
        vk = mine[0] if len(mine) == 1 else (tuple(sorted({e for k in mine for e in k if k != ("R",)})) or ("R",))
        out[b["id"]] = vk == bar_key(b["notes"])
    return out


def compare(job_dir):
    var = os.path.join(job_dir, "var")
    with open(os.path.join(var, "plan.json"), encoding="utf-8") as f:
        pl = json.load(f)
    with open(os.path.join(job_dir, "out", "manifest.json"), encoding="utf-8") as f:
        man = json.load(f)
    by_img = {os.path.normpath(os.path.join("out", pg["image"])).replace(os.sep, "/"): pg
              for pg in man.get("pages", []) + man.get("empty", [])}
    # "fill_bad": of the reader's differing words, those that are only "the bar does not fill
    # its metre" while the readers have the notes of the reading: no doubt on an upbeat
    res = defaultdict(lambda: {"homr": [0, 0], "reader": [0, 0], "fill_bad": 0})
    for p in pl["pages"]:
        pg = by_img.get(p["image"])
        if pg is None:
            continue
        kept = set(p["bars"])
        # a bar on a line without a clef of its own (the "start" omrpipe carry gives it): homr
        # reads the variant's system alone, on a guessed clef, so its notes say nothing here
        bars = [b for b in pg["bars"] if b["id"] in kept and "start" not in b]
        sp = staff_space(pg["bars"])
        for name in sorted(p["homr"]):
            v = p["homr"][name]
            words = compare_page(bars, _variant_bars(os.path.join(job_dir, v["image"]), v["matrix"]), sp)
            for bid, agrees in words.items():
                res[bid]["homr"][0] += 1
                res[bid]["homr"][1] += not agrees
    kept_all = {b for p in pl["pages"] for b in p["bars"]}
    for mf in reader_manifests(job_dir):
        path = os.path.join(job_dir, os.path.dirname(mf), "reader.json")
        try:
            with open(path, encoding="utf-8") as f:
                rd = json.load(f).get("bars", {})
        except (OSError, ValueError):
            continue
        for bid, v in rd.items():
            if bid not in kept_all:
                continue
            res[bid]["reader"][0] += 1
            res[bid]["reader"][1] += not v.get("agrees")
            res[bid]["fill_bad"] += not v.get("agrees") and v.get("why") == "fill_bad"
    _dump({"version": 1, "pre": pl["pre"], "bars": {k: res[k] for k in sorted(res)}},
          os.path.join(job_dir, "out", "variants.json"))
    print(f"variants: {len(res)} bars with a word")
    return 0


def _dump(obj, path):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, indent=1, sort_keys=True)
        f.write("\n")
    os.replace(tmp, path)


MODEL = "variants"          # the packaged re-scoring model (risk.PACKAGED: risk_model.variants.json)
ENGINES = ("homr", "e11-reader")


def skip_reason(cfg):
    """Why the stage cannot run with this configuration (an omrsvc Config), or None.
    Both engines are needed: the re-scoring model was fitted with the words of both."""
    from . import risk
    missing = [e for e in ENGINES if e not in cfg.engines]
    if missing:
        return "no engine " + " or ".join(missing) + " configured"
    model = cfg.variant_risk_model or MODEL
    if risk.load(model) is None:
        return f"risk model {model} not found"
    return None


def run_stage(job_dir, cfg, stage, homr_options, min_marked=0):
    """The stage after the first review, as the service and `omrpipe work run` run it:
    plan, homr on the variant images (with the page's --prefix file where `work read` wrote
    one), the map reader on each variant manifest, compare. stage(name, engine, args,
    items, creates) -> {item: error} runs one engine (the caller's runner). Returns
    {"ran": True, "pages", "systems", "kept", "model"} -- then the caller sets job.json
    "risk_model" to "model" and reviews again -- or {"ran": False, "reason"} when a step
    failed (out/variants.json removed: the first review stands)."""
    def failed(what, err):
        _remove(job_dir, "out/variants.json")
        return {"ran": False, "reason": f"{what} failed (" + "; ".join(sorted(err.values())) + ")"}
    # a runner skips a step whose files exist: the plan and the words follow this first review
    _remove(job_dir, "var/plan.json", "out/variants.json")
    err = stage("variants", "omrpipe", ["variants", "plan", "--job", "{dir}", "--pre", str(cfg.variant_pre)]
                + (["--min-marked", str(min_marked)] if min_marked else []),
                ["job.json"], ["var/plan.json"])
    if err:
        return failed("planning", err)
    with open(os.path.join(job_dir, "var", "plan.json"), encoding="utf-8") as f:
        if not json.load(f)["pages"]:
            return {"ran": False, "nothing_to_do": True,
                    "reason": f"no page with {min_marked} or more marked bars" if min_marked else "no doubtful bar"}
    items = homr_items(job_dir)
    groups = {True: [], False: []}
    for i in items:
        groups[os.path.exists(os.path.join(job_dir, os.path.splitext(i)[0] + ".prefix.json"))].append(i)
    for with_prefix, group in sorted(groups.items()):
        if group:
            err = stage("variants-read" + ("-prefix" if with_prefix else ""), "homr",
                        ["--no-title"] + [o for o in homr_options if o != "--no-title"]
                        + (["--prefix", "{path_stem}.prefix.json"] if with_prefix else []) + ["{}"],
                        group, ["{path_stem}.musicxml"])
            if err:
                return failed("homr", err)
    for mf in reader_manifests(job_dir):
        err = stage("variants-reader", "e11-reader", reader_task_args(job_dir, cfg.threads, mf),
                    [mf], [os.path.dirname(mf) + "/reader.json"])
        if err:
            return failed("the map reader", err)
    err = stage("variants-compare", "omrpipe", ["variants", "compare", "--job", "{dir}"],
                ["job.json"], ["out/variants.json"])
    if err:
        return failed("comparing", err)
    with open(os.path.join(job_dir, "var", "plan.json"), encoding="utf-8") as f:
        pl = json.load(f)
    # the first review moves aside (out/review.first.json), so that the runner reviews again
    os.replace(os.path.join(job_dir, "out", "review.json"), os.path.join(job_dir, "out", "review.first.json"))
    _remove(job_dir, "out/provenance.json", "out/result.zip")
    return {"ran": True, "pre": pl["pre"], "pages": len(pl["pages"]),
            "systems": sum(p["systems"] for p in pl["pages"]), "kept": sum(p["kept"] for p in pl["pages"]),
            "model": cfg.variant_risk_model or MODEL}


def restore_first(job_dir):
    """The second review failed: the first one stands again."""
    first = os.path.join(job_dir, "out", "review.first.json")
    if os.path.exists(first):
        os.replace(first, os.path.join(job_dir, "out", "review.json"))
    _remove(job_dir, "out/variants.json")


def _remove(job_dir, *paths):
    for p in paths:
        try:
            os.remove(os.path.join(job_dir, p))
        except OSError:
            pass


def main(action, job_dir, pre=PRE, min_marked=0):
    if action == "plan":
        return plan(job_dir, pre, min_marked)
    if action == "compare":
        return compare(job_dir)
    raise ValueError(action)

