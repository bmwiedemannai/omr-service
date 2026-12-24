"""work: a whole work (many pages, several sources) through the pipeline, from a manifest.

usage: omrpipe work pages    WORK.json SOURCE MOVEMENT   the PDF pages -> JOB/in/pNNN-t1.png
       omrpipe work propose  WORK.json SOURCE MOVEMENT   what the reader found on every page
       omrpipe work job      WORK.json SOURCE MOVEMENT   write JOB/job.json for assemble
       omrpipe work prefix   WORK.json SOURCE MOVEMENT   JOB/page/pNNN-t1.prefix.json for the reader
       omrpipe work read     WORK.json SOURCE MOVEMENT   homr-n9a on the farm over JOB/page, with them
                                                 (--homr ENGINE: another homr engine, e.g. homr-svc = shipped transformer)
       omrpipe work run      WORK.json SOURCE MOVEMENT [MOVEMENT ...] | all
                                                 job, assemble, checker, map reader, review, bars;
                                                 then `adapt` over the source (--no-adapt: not)
       omrpipe work adapt    WORK.json SOURCE [MOVEMENT ...]   the map reader fine-tuned on the
                                                 source's own bars, read again, reviewed again
                                                 (see omrpipe/adapt.py)
       omrpipe work bars     WORK.json SOURCE MOVEMENT   JOB/out/score.musicxml -> JOB/out/work-bars.json
       omrpipe work truth    WORK.json MOVEMENT SOURCE SOURCE [--also SOURCE] [--out FILE]
       omrpipe work lytruth  WORK.json MOVEMENT [--out FILE]  truth from a LilyPond file
       omrpipe work truthcheck WORK.json all | MOVEMENT ... [--truth DIR]   is the truth still
                                                 what its source says (omrpipe/truthcheck.py)
       omrpipe work score    WORK.json SOURCE MOVEMENT [--truth FILE]

The manifest (WORK.json, next to the PDFs) says what no reader can know and what a
reader gets wrong most easily on a full score: which staff is which part.

  {"version": 1,
   "work": {"composer": "...", "title": "...", "catalogue": "..."},
   "parts": [{"id": "S", "name": "Soprano", "clef": "G2"}, ...],      score order;
                                                 "voices": 2: two voices share the staff
   "movements": [{"nr": 1, "title": "...", "key": 2, "time": "4/4", "bars": 72,
                  "ly": {"file": "x.ly", "staves": ["S", "A"]}}, ...],   see lytruth below
   "sources": {"NAME": {
       "file": "x.pdf", "kind": "scan" | "born-digital" | "photo", "what": "full score, ...",
                                                 ("photo": the checker's photo mode, omrpipe.checker)
       "dpi": 300, "language": "none",
       "files": ["a.jpg", "b.jpg"],              instead of "file": page images (photos);
                                                 "pages" then counts in this list
       "reader_model": "synth/e11c/...reader.pt",  the map reader's models for this
       "detector": "synth/model/unet_det_N_v6photo.pt",  source (default reader v4,
                                                 detector v9gen2; relative to E11C_WORK)
       "movements": {"1": {
           "pages": [1, 14],                     first and last PDF page
           "staves": ["Tr", "Ob", null, "S"],    the staffs of a system, top to bottom;
                                                 null: a staff that is no part (left empty)
           "page_staves": {"2": [["Tr", "Ob"], ["Tr", "Ob"]],   pages with other systems:
                           "14": [["Tr", "Ob"], "skip"]},       every system of the page;
                                                 "skip" first or last: another movement
           "systems": {"1": 1},                  systems per page where it is not the default
           "systems_default": 2,
           "page_bars": {"1": [4], "2": [5, 5]}  bars per system, where known
       }}}}}

JOB is <dir of WORK.json>/work/SOURCE/mNN, a job directory as the service makes them
(omrsvc/jobs.py), so every stage of the service runs on it unchanged: `omrpipe ingest`,
the reader, `omrpipe assemble`, the checker, `omrpipe review`. `job` turns the
manifest into the job options "staves", "page_bars" and "part_names", in job page
numbers (1 = the first page of the movement).

`prefix` writes, per page, the clef of each part of a system as homr --prefix FILE
takes it, replace-only ("put_in": false): homr keeps what it reads unless it reads
another clef than the manifest's, and never forces a key or a time (forcing the key
made homr drop accidentals on BWV 248). Pages whose systems are not all alike get no
file. `read` runs homr-n9a over the job's pages on the farm with those files (as the
service reads an upload; MUSIC_FARM names the client command).

`propose` prints, per page, the systems the reader found (staffs, bars by the
barlines, clefs read; the part names where `omrpipe text` was run on the page) next to
what the manifest says, so that a manifest is written by confirming this listing
against the page and not by counting staffs.

A source of page images ("files") is a pile of photos: `pages` puts the movement's
photos into JOB/in/ as they are, and `omrpipe ingest --turn auto` makes them upright.
A part of the manifest is a printed staff; where two voices share a staff (a choir
on two staffs) the part holds both, and a bar is all its noteheads.

`lytruth` takes the truth of a movement from a LilyPond file somebody made by hand
(movement "ly": the file, and the part of each of its staffs top to bottom; default:
the parts in order). The file is read by LilyPond itself (omrpipe/lynotes.py). Such a
truth is as good as the hand that made it.

`bars` writes the score part by part and bar by bar as sets of noteheads
("onset:pitch/duration"; a note tied to the one before counts like any other, so a
tie over a system break, which no reader of one page can see, does not make a bar
differ; ties themselves are not compared) with the review marks of every bar.
`truth` lays the bars of two readings of clean (born-digital) sources side by side:
where both have the same notes that is the truth, where they differ the bar is listed
as open. `score` holds a source's bars against the truth: bars right before review,
wrong bars that carry a mark, right bars that carry one, wrong bars without; once over
all bars and once over the bars that have notes (a full score is mostly rests for a
choir, and a rest bar is right even on a page that was not read at all).
"""
import glob
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import threading

from . import musicxml
from . import checker
from . import reader as map_reader

from .risk import MARK_RISK      # a bar counts as marked for review from this risk on
NOT_READ = {"layout.page_not_read", "layout.bar_misplaced"}     # placeholders, not readings


def load(path):
    with open(path, encoding="utf-8") as f:
        work = json.load(f)
    work["_dir"] = os.path.dirname(os.path.abspath(path))
    return work


def _dump(obj, path):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, indent=1, sort_keys=True, ensure_ascii=False)
        f.write("\n")


def risk_source(work, source):
    """The source's name in the risk model ("gloria-d/ricordi"): the source's own
    "risk_source", else the work's "name" (work.json "work": {"name": ...}) and the
    source, else the directory of work.json and the source. A copy of a work.json in
    another directory keeps its name only with "name" (a re-run of 30 Nov 2026 in
    "viv-pre" got "viv-pre/ricordi", unknown to the model, and with it the assumed base)."""
    src = work.get("sources", {}).get(source, {})
    if src.get("risk_source"):
        return src["risk_source"]
    name = work.get("work", {}).get("name") or os.path.basename(work["_dir"])
    return f"{name}/{source}"


def job_dir(work, source, mvt):
    return os.path.join(work["_dir"], "work", source, f"m{int(mvt):02d}")


def _mvt(work, source, mvt):
    try:
        return work["sources"][source]["movements"][str(int(mvt))]
    except KeyError:
        raise SystemExit(f"the manifest has no movement {mvt} for source {source}")


def _page_spec(work, source, mvt):
    """{job page: [system, ...]} with part indexes, and {job page: [bars per system]}."""
    ids = [p["id"] for p in work["parts"]]
    m = _mvt(work, source, mvt)
    first, last = m["pages"]

    def system(names):
        if names == "skip":
            return "skip"
        bad = [n for n in names if n is not None and n not in ids]
        if bad:
            raise SystemExit(f"{source} movement {mvt}: unknown part {bad[0]!r}")
        return [None if n is None else ids.index(n) for n in names]
    staves, bars = {}, {}
    for pdf_page in range(first, last + 1):
        page = pdf_page - first + 1
        told = m.get("page_staves", {}).get(str(pdf_page))
        if told is None and m.get("staves"):
            n = m.get("systems", {}).get(str(pdf_page), m.get("systems_default", 1))
            told = [m["staves"]] * n
        if told is not None:
            staves[str(page)] = [system(s) for s in told]
        if str(pdf_page) in m.get("page_bars", {}):
            bars[str(page)] = m["page_bars"][str(pdf_page)]
    return staves, bars


def pages(work, source, mvt):
    """Render the movement's PDF pages into the job directory (in/pNNN-t1.png)."""
    src = work["sources"][source]
    first, last = _mvt(work, source, mvt)["pages"]
    job = job_dir(work, source, mvt)
    for d in ("in", "page", "log", "farm", "out"):
        os.makedirs(os.path.join(job, d), exist_ok=True)
    if "files" in src:                   # page images: as they are, like an upload
        for old in glob.glob(os.path.join(job, "in", "p[0-9][0-9][0-9]-t1.*")):
            os.remove(old)
        for n, name in enumerate(src["files"][first - 1:last], 1):
            shutil.copyfile(os.path.join(work["_dir"], name), os.path.join(
                job, "in", f"p{n:03d}-t1{os.path.splitext(name)[1].lower()}"))
        return 0
    done = sorted(glob.glob(os.path.join(job, "in", "p[0-9][0-9][0-9]-t1.png")))
    if len(done) == last - first + 1:
        return 0
    for old in done + glob.glob(os.path.join(job, "in", "pdfpage-*.png")):
        os.remove(old)
    subprocess.run(["pdftoppm", "-r", str(src.get("dpi", 300)), "-gray", "-png", "-f", str(first),
                    "-l", str(last), os.path.join(work["_dir"], src["file"]),
                    os.path.join(job, "in", "pdfpage")], check=True)
    for n, page in enumerate(sorted(glob.glob(os.path.join(job, "in", "pdfpage-*.png"))), 1):
        os.replace(page, os.path.join(job, "in", f"p{n:03d}-t1.png"))
    return 0


def write_job(work, source, mvt):
    src = work["sources"][source]
    job = job_dir(work, source, mvt)
    staves, bars = _page_spec(work, source, mvt)
    entries = []
    for image in sorted(glob.glob(os.path.join(job, "page", "p[0-9][0-9][0-9]-t1.png"))):
        stem = os.path.basename(image)[:-4]
        take = {"take": 1, "image": f"page/{stem}.png", "upload": f"in/{stem}.png"}
        if os.path.exists(os.path.join(job, "page", stem + ".musicxml")):
            take["reading"] = f"page/{stem}.musicxml"
            take["layout"] = f"page/{stem}.layout.json"
            if src.get("language", "none") != "none" and \
                    os.path.exists(os.path.join(job, "page", stem + ".text.json")):
                take["text"] = f"page/{stem}.text.json"
            second = sorted(glob.glob(os.path.join(job, "aud", stem + "*.mxl")))
            if second:                   # a second reader was run on the page (as the service does)
                take["second"] = [os.path.relpath(x, job) for x in second]
                take["second_engine"] = src.get("second_engine", "Audiveris")
        entries.append({"page": int(stem[1:4]), "takes": [take]})
    movement = next((x for x in work.get("movements", []) if x["nr"] == int(mvt)), {})
    title = " ".join(x for x in (work.get("work", {}).get("title"), movement.get("title")) if x)
    _dump({"title": title, "layout": "asis", "language": src.get("language", "none"),
           "part_names": [p.get("name") or p["id"] for p in work["parts"]],
           "part_clefs": [p.get("clef") for p in work["parts"]],
           "split_pieces": False, "staves": staves, "page_bars": bars,
           "risk_source": risk_source(work, source),
           **({"key": movement["key"]} if "key" in movement else {}),   # for omrpipe reader
           **{k: src[k] for k in ("reader_model", "detector") if src.get(k)},
           **({"input": "photo" if src["kind"] == "photo" else "scan"} if src.get("kind") else {}),
           "pages": entries, "problems": []}, os.path.join(job, "job.json"))
    return 0


def page_prefix(work, source, mvt):
    """{job page: prefix} for homr --prefix, see the module doc: the clef of every part of
    a system, replace-only ("put_in": false), where the systems of a page are alike."""
    first, last = _mvt(work, source, mvt)["pages"]
    staves, _bars = _page_spec(work, source, mvt)
    out = {}
    for page in range(1, last - first + 2):
        systems = [s for s in staves.get(str(page), []) if s != "skip"]
        if systems and all(s == systems[0] for s in systems):
            parts = [{"clef": work["parts"][i]["clef"]} if i is not None and work["parts"][i].get("clef")
                     else {} for i in systems[0]]
            if any(parts):
                out[page] = {"put_in": False, "parts": parts}
    return out


def write_prefix(work, source, mvt):
    job = job_dir(work, source, mvt)
    os.makedirs(os.path.join(job, "page"), exist_ok=True)
    for old in glob.glob(os.path.join(job, "page", "p[0-9][0-9][0-9]-t1.prefix.json")):
        os.remove(old)
    for page, prefix in page_prefix(work, source, mvt).items():
        _dump(prefix, os.path.join(job, "page", f"p{page:03d}-t1.prefix.json"))
    return 0


HOMR_OPTIONS = ["--no-title", "--write-layout", "--octave-clefs", "--repair-tuplets",
                "--output-barline-checks", "--gpu", "no"]       # as the service reads a page


def read(work, source, mvt, engine="homr-n9a"):
    """Read the job's page images on the farm (music-farm map, engine homr-n9a by default) as the
    service does, each page with its --prefix file where `prefix` wrote one."""
    job = job_dir(work, source, mvt)
    write_prefix(work, source, mvt)
    farm = shlex.split(os.environ.get("MUSIC_FARM", "music-farm"))
    pages = sorted(os.path.relpath(p, job) for p in glob.glob(os.path.join(job, "page", "p[0-9][0-9][0-9]-t1.png")))
    groups = {True: [], False: []}
    for p in pages:
        groups[os.path.exists(os.path.join(job, p[:-4] + ".prefix.json"))].append(p)
    rc = 0
    for with_prefix, items in groups.items():
        if not items:
            continue
        name = "read-prefix" if with_prefix else "read"
        with open(os.path.join(job, "farm", f"{name}.items"), "w", encoding="utf-8") as f:
            f.write("".join(i + "\n" for i in items))
        task = ["creates=page/{stem}.musicxml", "creates=page/{stem}.layout.json",
                "log=log/read-{name}.log", engine] + HOMR_OPTIONS
        if with_prefix:
            task += ["--prefix", "page/{stem}.prefix.json"]
        rc |= subprocess.run(farm + ["map", "--quiet", "--items", f"farm/{name}.items", "--report",
                                     f"farm/{name}.jsonl", "-t", shlex.join(task + ["{}"])],
                             cwd=job).returncode
    return rc
    return 0


def run(work, source, mvt, config=None):
    """job.json, then every stage after the reading as the service runs it, with the
    engines of the service's configuration (local or on the farm): assemble, the
    checker, the map reader, review, the variant stage (with review again; on unless
    the configuration says variant_stage = no); then the bars of the movement (`bars`). The page
    readings must be there (`read`). A stage that fails is reported and the rest runs,
    as in the service: without the checker or the reader a bar gets fewer signs."""
    from omrsvc import config as svc_config, runner
    from . import variants
    path = config or os.path.expanduser(os.environ.get(
        "OMR_SERVICE_CONF", "~/.config/omr-service/omr-service.conf"))
    cfg = svc_config.Config(path, need_users=False)
    write_job(work, source, mvt)
    job = job_dir(work, source, mvt)
    for d in ("log", "farm"):
        os.makedirs(os.path.join(job, d), exist_ok=True)
    shutil.rmtree(os.path.join(job, "out"), ignore_errors=True)
    os.makedirs(os.path.join(job, "out"))
    cancel = threading.Event()

    def stage(name, engine, args, items, creates):
        if engine not in cfg.engines:
            print(f"{job}: no engine {engine}, {name} skipped", file=sys.stderr)
            return {}
        errors = runner.run_stage(cfg, job, runner.Stage(name, engine, args, items, creates), cancel)
        for item, err in sorted(errors.items()):
            print(f"{job}: {name} {item}: {err}", file=sys.stderr)
        return errors
    if stage("assemble", "omrpipe", ["assemble", "--job", "{dir}"], ["job.json"],
             ["out/score.musicxml"]):
        return 1
    stage("check", "e11-check", checker.task_args(job, cfg.threads),
          ["out/manifest.json"], ["out/check.json"])
    stage("reader", "e11-reader", map_reader.task_args(job, cfg.threads), ["out/manifest.json"],
          ["out/reader.json"])
    if cfg.variant_stage:
        why = variants.skip_reason(cfg)
        _set_job(job, variant_stage={"ran": False, "reason": "skipped: " + why} if why else {"ran": False})
        if why:
            print(f"{job}: variant stage skipped: {why}; the first review stands", file=sys.stderr)
    if stage("review", "omrpipe", ["review", "--job", "{dir}"], ["job.json"], ["out/review.json"]):
        return 1
    if cfg.variant_stage and not why:
        # the variant stage (omrpipe/variants.py), as the service runs it
        res = variants.run_stage(job, cfg, stage, HOMR_OPTIONS)
        if res["ran"]:
            _set_job(job, variant_stage=res, risk_model=res["model"])
            if stage("review", "omrpipe", ["review", "--job", "{dir}"], ["job.json"], ["out/review.json"]):
                variants.restore_first(job)
                res = {"ran": False, "reason": "the second review failed"}
        if not res["ran"]:
            print(f"{job}: variant stage: {res['reason']}; the first review stands", file=sys.stderr)
            _set_job(job, variant_stage=res, risk_model=None)
            os.remove(os.path.join(job, "out", "review.json"))      # the summary says why
            if stage("review", "omrpipe", ["review", "--job", "{dir}"], ["job.json"], ["out/review.json"]):
                return 1
    return bars(work, source, mvt)


def _set_job(job, **kv):
    """job.json with these keys set (None: removed)."""
    path = os.path.join(job, "job.json")
    with open(path, encoding="utf-8") as f:
        spec = json.load(f)
    for k, v in kv.items():
        if v is None:
            spec.pop(k, None)
        else:
            spec[k] = v
    _dump(spec, path)


def propose(work, source, mvt):
    from .layout import Layout
    job = job_dir(work, source, mvt)
    first = _mvt(work, source, mvt)["pages"][0]
    ids = [p["id"] for p in work["parts"]]
    staves, bars = _page_spec(work, source, mvt)
    for path in sorted(glob.glob(os.path.join(job, "page", "p[0-9][0-9][0-9]-t1.layout.json"))):
        page = int(os.path.basename(path)[1:4])
        lay = Layout(path)
        told = staves.get(str(page))
        print(f"page {page} (PDF {page + first - 1}): told "
              + (json.dumps([s if s == "skip" else [None if x is None else ids[x] for x in s]
                             for s in told]) if told else "nothing")
              + (f", bars {bars[str(page)]}" if str(page) in bars else ""))
        text = path[:-len(".layout.json")] + ".text.json"
        if os.path.exists(text):                 # `omrpipe text PAGE.png`: the names left of the staffs
            with open(text, encoding="utf-8") as f:
                labels = json.load(f).get("labels", [])
            print("  part names read: " + ", ".join(
                f"system {x['system'] + 1} staff {x['staff'] + 1} '{x['text']}'" for x in labels))
        for k, sec in enumerate(lay.sections):
            score = musicxml.read(os.path.join(lay.dir, sec["file"]))
            clefs = {}
            for a in score.attrs:
                if a.kind == "clef":
                    clefs.setdefault(a.part, a.value)
            print(f"  file {k + 1}: {len(score.bars)} parts, bars {sorted(set(score.bars))}, "
                  f"clefs {[clefs.get(i, '?') for i in range(len(score.bars))]}")
            for si in sec["systems"]:
                print(f"    system {si + 1}: {len(lay.systems[si]['staffs'])} staffs, "
                      f"{lay.bars_in(si)} bars by the barlines")
    return 0


def bars(work, source, mvt):
    """out/work-bars.json: {part id: [{"bar", "notes", "page", "marks", "risk"}]}."""
    job = job_dir(work, source, mvt)
    out = os.path.join(job, "out")
    score = musicxml.read(os.path.join(out, "score.musicxml"))
    with open(os.path.join(out, "bars.json"), encoding="utf-8") as f:
        rows = {(r["part"], r["bar"]): r for r in json.load(f)["bars"]}
    marks = {}
    review = os.path.join(out, "review.json")
    if os.path.exists(review):
        with open(review, encoding="utf-8") as f:
            for item in json.load(f)["items"]:
                if item["kind"] == "bar" and item.get("part") and item.get("bar"):
                    key = (int(item["part"][1:]), item["bar"])
                    entry = marks.setdefault(key, {"risk": 0, "codes": set()})
                    entry["risk"] = max(entry["risk"], item.get("risk") or 0)
                    entry["codes"] |= {r["code"] for r in item["reasons"]}
    by = {}
    for n in score.notes:
        by.setdefault((n.part, n.bar), []).append(n)
    clef_at = {}                         # (part, bar) -> the clef the reader set there
    for a in score.attrs:
        if a.kind == "clef":
            clef_at[(a.part, a.bar)] = a.value
    result = {}
    for pi, part in enumerate(work["parts"]):
        if pi >= len(score.bars):
            break
        # the manifest knows a clef with an 8 below it (a tenor in the treble clef); a
        # reader that missed the 8 has every note an octave too high
        low = part.get("clef", "").endswith("-8")
        clef, entries = None, []
        for b in range(score.bars[pi]):
            clef = clef_at.get((pi, b), clef)
            mark = marks.get((pi + 1, b + 1), {})
            shift = -12 if low and clef and not clef.endswith("-8") else 0
            notes = by.get((pi, b), [])
            tokens = sorted(musicxml.fmt(n.onset, n.midi + shift, n.dur) for n in notes
                            if n.midi is not None and not n.grace)
            if part.get("voices", 1) > 1:        # one notehead with two stems is one notehead
                tokens = sorted(set(tokens))
            entries.append({"bar": b + 1, "notes": tokens,
                            "page": rows.get((pi + 1, b + 1), {}).get("page"),
                            "shown": rows.get((pi + 1, b + 1), {}).get("shown", True),
                            "risk": mark.get("risk", 0),
                            "marks": sorted(mark.get("codes", ()))
                            + (["work.clef_octave_from_manifest"] if shift and tokens else [])})
        result[part["id"]] = entries
    _dump(result, os.path.join(out, "work-bars.json"))
    return 0


def _bars_of(work, source, mvt):
    path = os.path.join(job_dir(work, source, mvt), "out", "work-bars.json")
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def truth(work, mvt, a, b, out=None, parts=None, also=None):
    """Two readings of clean sources side by side. Same notes: truth. Else: open,
    unless a third source (also) has the notes of one of the two, or the bar is
    settled by hand in truth/mNN.settled.json:
      {"S": {"43": {"notes": [...], "why": "..."}},
       "variants": {"SOURCE": {"T": {"43": {"notes": [...], "why": "..."}}}}}
    "variants" holds what one source prints differently (seen on its page): that is
    the truth for this source and no reading error."""
    ra, rb = _bars_of(work, a, mvt), _bars_of(work, b, mvt)
    rc = _bars_of(work, also, mvt) if also else {}
    settled_path = os.path.join(work["_dir"], "truth", f"m{int(mvt):02d}.settled.json")
    settled = {}
    if os.path.exists(settled_path):
        with open(settled_path, encoding="utf-8") as f:
            settled = json.load(f)
    movement = next((x for x in work.get("movements", []) if x["nr"] == int(mvt)), {})
    result = {"sources": [a, b] + ([also] if also else []), "movement": int(mvt), "parts": {}, "open": []}
    for part in parts or [p["id"] for p in work["parts"]]:
        if part not in ra or part not in rb:
            continue
        n = movement.get("bars") or max(len(ra[part]), len(rb[part]))
        if len(ra[part]) != n or len(rb[part]) != n:
            result["open"].append({"part": part, "detail": f"{a} has {len(ra[part])} bars, {b} has "
                                   f"{len(rb[part])}, the movement has {n}"})
        rows = []

        def reading(bars_of, i):
            """A bar as a source has it; None where it has none (the page was not used,
            or the staff has another number of bars than its system)."""
            row = bars_of[part][i] if part in bars_of and i < len(bars_of[part]) else None
            return None if row is None or NOT_READ & set(row["marks"]) else row
        for i in range(n):
            x, y, z = reading(ra, i), reading(rb, i), reading(rc, i)
            by_hand = settled.get(part, {}).get(str(i + 1))
            if by_hand:
                rows.append({"bar": i + 1, "notes": sorted(by_hand["notes"]), "source": "settled",
                             "why": by_hand.get("why", "")})
            elif x and y and x["notes"] == y["notes"]:
                rows.append({"bar": i + 1, "notes": x["notes"], "source": "agree"})
            elif z and ((x and x["notes"] == z["notes"]) or (y and y["notes"] == z["notes"])):
                rows.append({"bar": i + 1, "notes": z["notes"],
                             "source": f"{a if x and x['notes'] == z['notes'] else b}+{also}"})
            else:
                rows.append({"bar": i + 1, "notes": None, "source": "open",
                             a: x["notes"] if x else None, b: y["notes"] if y else None})
                result["open"].append({"part": part, "bar": i + 1,
                                       a: x["notes"] if x else None, b: y["notes"] if y else None,
                                       "pages": [x["page"] if x else None, y["page"] if y else None]})
        result["parts"][part] = rows
    result["variants"] = settled.get("variants", {})
    path = out or os.path.join(work["_dir"], "truth", f"m{int(mvt):02d}.json")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    _dump(result, path)
    kinds = {}
    for rows in result["parts"].values():
        for r in rows:
            kinds[r["source"]] = kinds.get(r["source"], 0) + 1
    print(f"{path}: " + ", ".join(f"{k} {n}" for k, n in sorted(kinds.items())))
    return 0


def lytruth_data(work, mvt):
    """The truth of a movement as its LilyPond file gives it now (not written)."""
    from . import lynotes
    from . import truthcheck
    movement = next((x for x in work.get("movements", []) if x["nr"] == int(mvt)), {})
    spec = movement.get("ly")
    if not spec:
        raise SystemExit(f"the manifest names no LilyPond file (\"ly\") for movement {mvt}")
    ids = [p["id"] for p in work["parts"]]
    source = os.path.join(work["_dir"], spec["file"])
    read = lynotes.staves(source)
    names = spec.get("staves") or ids[:len(read["staves"])]
    if len(names) != len(read["staves"]) or any(n is not None and n not in ids for n in names):
        raise SystemExit(f"movement {mvt}: {spec['file']} has {len(read['staves'])} staffs "
                         f"({[s['id'] for s in read['staves']]}), the manifest names {names}")
    return {"sources": [spec["file"]], "movement": int(mvt), "open": [], "variants": {},
            "source_sha256": {spec["file"]: truthcheck.sha256_file(source)},
            "parts": {name: [{"bar": i + 1, "notes": notes, "source": "ly"}
                             for i, notes in enumerate(staff["bars"])]
                      for name, staff in zip(names, read["staves"]) if name is not None}}


def lytruth(work, mvt, out=None):
    """The truth of a movement from its LilyPond file: truth/mNN.json like `truth`, with
    the file's sha256 ("source_sha256"), by which truthcheck knows a truth that is older
    than its source."""
    result = lytruth_data(work, mvt)
    path = out or os.path.join(work["_dir"], "truth", f"m{int(mvt):02d}.json")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    _dump(result, path)
    print(f"{path}: {len(next(iter(result['parts'].values()), []))} bars, parts {', '.join(result['parts'])}")
    return 0


def score(work, source, mvt, truth_path=None, parts=None):
    """The headline numbers of a source against the truth, per part and in all."""
    path = truth_path or os.path.join(work["_dir"], "truth", f"m{int(mvt):02d}.json")
    from . import truthcheck
    truthcheck.require(work, mvt, path)          # no numbers against a stale truth
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    true = data["parts"]
    for part, bars_ in data.get("variants", {}).get(source, {}).items():
        for number, entry in bars_.items():       # what this source prints differently
            true[part][int(number) - 1] = dict(true[part][int(number) - 1],
                                               notes=sorted(entry["notes"]), source="variant")
    read = _bars_of(work, source, mvt)
    result = {"source": source, "movement": int(mvt), "parts": {}, "wrong": [],
              "truth": truthcheck.describe(path, work)}
    total = {"bars": 0, "right": 0, "wrong": 0, "wrong_marked": 0, "right_marked": 0, "no_truth": 0,
             "not_read": 0}
    with_notes = dict(total)             # the same counts over the bars that have notes
    for part in parts or sorted(true, key=[p["id"] for p in work["parts"]].index):
        if part not in true:
            continue
        got = read.get(part, [])
        c = dict.fromkeys(total, 0)
        for row in true[part]:
            if row["notes"] is None:
                c["no_truth"] += 1
                continue
            mine = got[row["bar"] - 1] if row["bar"] <= len(got) else None
            marked = bool(mine) and mine["risk"] >= MARK_RISK
            right = bool(mine) and mine["notes"] == row["notes"]
            for counts in [c] + ([with_notes] if row["notes"] else []):
                counts["bars"] += 1
                counts["not_read"] += bool(mine) and bool(NOT_READ & set(mine["marks"]))
                counts["right" if right else "wrong"] += 1
                counts["right_marked" if right else "wrong_marked"] += marked
            if not right:
                result["wrong"].append({"part": part, "bar": row["bar"], "truth": row["notes"],
                                        "read": mine["notes"] if mine else None, "marked": marked,
                                        "page": mine["page"] if mine else None,
                                        "marks": mine["marks"] if mine else []})
        result["parts"][part] = c
        for k in total:
            total[k] += c[k]
    result["all"], result["bars_with_notes"] = total, with_notes
    _dump(result, os.path.join(job_dir(work, source, mvt), "out", "work-score.json"))
    for name, c in list(result["parts"].items()) + [("all", total), ("with notes", with_notes)]:
        unmarked = c["bars"] - c["wrong_marked"] - c["right_marked"]
        print(f"{name:10} bars {c['bars']:4}  right {c['right']:4} "
              f"({100 * c['right'] / max(1, c['bars']):.1f} %)  wrong {c['wrong']:3}, marked "
              f"{c['wrong_marked']:3}  right bars marked {c['right_marked']:3} "
              f"({100 * c['right_marked'] / max(1, c['right']):.1f} %)  wrong among the "
              f"{unmarked} unmarked: {c['wrong'] - c['wrong_marked']}"
              + (f"  (no truth: {c['no_truth']})" if c["no_truth"] else "")
              + (f"  (placeholders of pages not used: {c['not_read']})" if c["not_read"] else ""))
    return 0


def rows(work, source, mvt, truth_path=None, parts=None):
    """out/work-rows.json: every bar that was read and has a truth, with what the risk
    model sees of it (risk.features) and whether it is right. This is what the model
    is fitted on (omrpipe risk fit)."""
    from . import risk
    path = truth_path or os.path.join(work["_dir"], "truth", f"m{int(mvt):02d}.json")
    from . import truthcheck
    truthcheck.require(work, mvt, path)          # no numbers against a stale truth
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    true = data["parts"]
    for part, bars_ in data.get("variants", {}).get(source, {}).items():
        for number, entry in bars_.items():
            true[part][int(number) - 1] = dict(true[part][int(number) - 1], notes=sorted(entry["notes"]))
    out = os.path.join(job_dir(work, source, mvt), "out")
    read = _bars_of(work, source, mvt)
    score_ = musicxml.read(os.path.join(out, "score.musicxml"))
    fill = risk.bar_fill(score_)
    shape = risk.shape_signs(score_, risk.notations(os.path.join(out, "score.musicxml")))   # R6b
    sounding = {}
    for n in score_.notes:
        if n.midi is not None and not n.grace:
            sounding.setdefault((n.part, n.bar), []).append(n)
    with open(os.path.join(out, "bars.json"), encoding="utf-8") as f:
        bar_rows = {(r["part"], r["bar"]): r for r in json.load(f)["bars"]}
    for key, value in risk.load_reader(out).items():      # the map reader, where it ran
        if key in bar_rows:
            bar_rows[key] = dict(bar_rows[key], reader=value)
    from .ledger_ink import load_ink
    for key, value in load_ink(out).items():              # the pixel ledger (E11d), where it ran
        if key in bar_rows:
            bar_rows[key] = dict(bar_rows[key], ink=value)
    check_path = os.path.join(out, "check.json")
    verdicts = {}
    if os.path.exists(check_path):
        with open(check_path, encoding="utf-8") as f:
            for key, value in sorted(json.load(f)["bars"].items()):
                m = re.fullmatch(r"P(\d+)/s\d+/b(\d+)", key)
                if m:
                    verdicts.setdefault((int(m[1]) - 1, int(m[2]) - 1), []).append(value)
    name = f"{os.path.basename(work['_dir'])}/{source}"
    ids = [p["id"] for p in work["parts"]]
    result = []
    for part in parts or sorted(true, key=ids.index):
        pi = ids.index(part)
        got = read.get(part, [])
        for row in true.get(part, []):
            mine = got[row["bar"] - 1] if row["bar"] <= len(got) else None
            if row["notes"] is None or not mine or not mine.get("shown", True) \
                    or NOT_READ & set(mine["marks"]):
                continue
            key = (pi, row["bar"] - 1)
            result.append({"source": name, "part": part, "bar": row["bar"], "movement": int(mvt),
                           "right": int(mine["notes"] == row["notes"]), "notes": len(row["notes"]),
                           "features": risk.features(sounding.get(key, []), verdicts.get(key, []),
                                                      fill.get(key, False),
                                                      dict(bar_rows.get((pi + 1, row["bar"])) or {},
                                                           shape=shape.get(key)))})
    _dump(result, os.path.join(out, "work-rows.json"))
    _dump(truthcheck.describe(path, work), os.path.join(out, "work-rows.truth.json"))
    print(f"{os.path.join(out, 'work-rows.json')}: {len(result)} bars, "
          f"{sum(1 for r in result if not r['right'])} wrong")
    return 0


def main(a):
    work = load(a.manifest)
    part_list = a.parts.split(",") if getattr(a, "parts", None) else None
    if a.action == "truth":
        return truth(work, a.names[0], a.names[1], a.names[2], a.out, part_list, a.also)
    if a.action == "lytruth":
        return lytruth(work, a.names[0], a.out)
    if a.action == "truthcheck":
        from . import truthcheck
        return truthcheck.main(work, a.names, a.truth)
    if a.action == "ledger":                 # R2: every page of the source accounted for
        from . import ledger
        return ledger.main(work, a.names[0], getattr(a, "survey", None), a.out)
    source, mvt = a.names[0], (a.names[1] if len(a.names) > 1 else None)
    if mvt is None and a.action != "adapt":
        raise SystemExit(f"work {a.action}: SOURCE MOVEMENT")
    if a.action == "pages":
        return pages(work, source, mvt)
    if a.action == "propose":
        return propose(work, source, mvt)
    if a.action == "job":
        return write_job(work, source, mvt)
    if a.action == "prefix":
        return write_prefix(work, source, mvt)
    if a.action == "read":
        return read(work, source, mvt, engine=a.homr)
    if a.action == "run":
        # SOURCE MOVEMENT [MOVEMENT ...] or SOURCE all; then the source's adaptation (E15,
        # omrpipe/adapt.py) over all of its movements that have a reading, unless --no-adapt;
        # an unchanged plan (same gold bars) reuses the trained model
        mvts = a.names[1:]
        if mvts == ["all"]:
            mvts = sorted(work["sources"][source]["movements"], key=int)
        rc = 0
        for m in mvts:
            rc |= run(work, source, m)
        if not getattr(a, "no_adapt", False):
            from . import adapt
            rc |= adapt.adapt(work, source, manifest=a.manifest)
        return rc
    if a.action == "adapt":
        from . import adapt
        return adapt.adapt(work, source, a.names[1:] or None, manifest=a.manifest)
    if a.action == "bars":
        return bars(work, source, mvt)
    if a.action == "score":
        return score(work, source, mvt, a.truth, part_list)
    if a.action == "rows":
        return rows(work, source, mvt, a.truth, part_list)
    print(f"unknown action {a.action}", file=sys.stderr)
    return 2
