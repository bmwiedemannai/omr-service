"""Jobs: their state in SQLite, their files in one directory each, and the pipeline.

A job directory (DATA/jobs/<id>/) has fixed relative paths, so nothing an engine
writes depends on where the directory is:
  in/p001-t1.jpg       the upload: page 1, take 1 (in/doc.pdf for a PDF)
  page/p001-t1.png     the page image every engine reads, and next to it the reading
                       page/p001-t1.musicxml
  job.json             pages, takes, options: the input of assemble and review
  out/                 score.musicxml, score.ly, score.pdf, review.json,
                       provenance.json, result.zip
  log/, farm/          engine logs, music-farm items and reports
SQLite holds what is not a file: owner, state, per-stage progress. Times and errors
live there and never in out/.
"""
import glob
import hashlib
import json
import os
import re
import shutil
import sqlite3
import threading
import time

from omrpipe import carry as map_carry
from omrpipe import checker
from omrpipe import reader as map_reader
from omrpipe import variants as map_variants

from . import runner

STAGES = ["pdf", "ingest", "read", "text", "second", "assemble", "check", "reader", "engrave",
          "review"]
ACTIVE = ("queued", "running")
OPTION_KEYS = ("title", "layout", "part_names", "joins", "split_pieces", "language", "fixes")
LAYOUTS = ("asis", "choir")
TAKE = re.compile(r"p(\d{3})-t(\d)\.(jpg|png|tif|pdf)$")


class JobError(Exception):
    """Something the user can fix; the text goes into the job's error."""


# what this project's homr branch is asked for: the layout file and ink mask, clefs with
# an 8 below them, tuplets fitted to their bar, and how sure it was of unusual barlines;
# the fp32 models on the CPU, as on the farm ("--gpu auto" would take the fp16 ones)
HOMR_OPTIONS = ["--write-layout", "--octave-clefs", "--repair-tuplets", "--output-barline-checks",
                "--gpu", "no"]


class Store:
    def __init__(self, cfg, served=lambda name: True):
        self.cfg = cfg
        self.served = served            # which files of out/ a job names as its outputs
        os.makedirs(os.path.join(cfg.data, "jobs"), exist_ok=True)
        self.db = sqlite3.connect(os.path.join(cfg.data, "omr-service.sqlite"),
                                  check_same_thread=False, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.lock = threading.RLock()
        self.changed = threading.Condition(self.lock)
        self.version = 0
        with self.lock:
            self.db.executescript("""
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS jobs(
                    id INTEGER PRIMARY KEY AUTOINCREMENT, owner TEXT NOT NULL,
                    state TEXT NOT NULL, options TEXT NOT NULL, error TEXT NOT NULL DEFAULT '',
                    warnings INTEGER NOT NULL DEFAULT 0, created REAL NOT NULL, updated REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS stages(
                    job INTEGER NOT NULL, name TEXT NOT NULL, state TEXT NOT NULL,
                    done INTEGER NOT NULL DEFAULT 0, total INTEGER NOT NULL DEFAULT 0,
                    error TEXT NOT NULL DEFAULT '', PRIMARY KEY(job, name));
                CREATE TABLE IF NOT EXISTS verdicts(
                    job INTEGER NOT NULL, item TEXT NOT NULL, verdict TEXT NOT NULL,
                    note TEXT NOT NULL, owner TEXT NOT NULL, said TEXT NOT NULL, at REAL NOT NULL,
                    PRIMARY KEY(job, item));
                CREATE TABLE IF NOT EXISTS takes(
                    job INTEGER NOT NULL, page INTEGER NOT NULL, take INTEGER NOT NULL,
                    file TEXT NOT NULL, sha256 TEXT NOT NULL, size INTEGER NOT NULL,
                    PRIMARY KEY(job, page, take));
            """)

    # ---- rows -----------------------------------------------------------------
    def _touch(self):
        self.version += 1
        self.changed.notify_all()

    def path(self, job_id, *parts):
        return os.path.join(self.cfg.data, "jobs", str(job_id), *parts)

    def create(self, owner, options):
        now = time.time()
        with self.lock:
            cur = self.db.execute(
                "INSERT INTO jobs(owner, state, options, created, updated) VALUES(?,?,?,?,?)",
                (owner, "new", json.dumps(options, sort_keys=True), now, now))
            job_id = cur.lastrowid
            for d in ("in", "page", "out", "log", "farm"):
                os.makedirs(self.path(job_id, d), exist_ok=True)
            self._touch()
        return job_id

    def get(self, job_id):
        with self.lock:
            row = self.db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
            if row is None:
                return None
            job = dict(row)
            job["options"] = json.loads(job["options"])
            job["stages"] = [dict(r) for r in self.db.execute(
                "SELECT name, state, done, total, error FROM stages WHERE job=?", (job_id,))]
            job["stages"].sort(key=lambda s: STAGES.index(s["name"]))
            job["takes"] = [dict(r) for r in self.db.execute(
                "SELECT page, take, file, sha256, size FROM takes WHERE job=? ORDER BY page, take",
                (job_id,))]
            job["outputs"] = []
            out = self.path(job_id, "out")
            if job["state"] in ("done", "failed") and os.path.isdir(out):
                job["outputs"] = sorted(f for f in os.listdir(out) if self.served(f))
            return job

    def list(self, owner):
        with self.lock:
            return [dict(r) for r in self.db.execute(
                "SELECT id, state, options, error, warnings, created FROM jobs WHERE owner=? "
                "ORDER BY id DESC", (owner,))]

    def set_state(self, job_id, state, error="", warnings=None):
        with self.lock:
            self.db.execute("UPDATE jobs SET state=?, error=?, updated=? WHERE id=?",
                            (state, error, time.time(), job_id))
            if warnings is not None:
                self.db.execute("UPDATE jobs SET warnings=? WHERE id=?", (warnings, job_id))
            self._touch()

    def set_options(self, job_id, options):
        with self.lock:
            self.db.execute("UPDATE jobs SET options=? WHERE id=?",
                            (json.dumps(options, sort_keys=True), job_id))
            self._touch()

    def set_stage(self, job_id, name, state, done=0, total=0, error=""):
        with self.lock:
            self.db.execute(
                "INSERT INTO stages(job, name, state, done, total, error) VALUES(?,?,?,?,?,?) "
                "ON CONFLICT(job, name) DO UPDATE SET state=excluded.state, done=excluded.done, "
                "total=excluded.total, error=excluded.error",
                (job_id, name, state, done, total, error))
            self._touch()

    def add_take(self, job_id, page, take, ext, sha256, size, tmp):
        """Put an upload in place; whatever was derived from an older upload of the
        same page and take goes away."""
        with self.lock:
            for old in glob.glob(self.path(job_id, "in", f"p{page:03d}-t{take}.*")) + \
                    glob.glob(self.path(job_id, "page", f"p{page:03d}-t{take}[._]*")):
                os.remove(old)
            name = f"p{page:03d}-t{take}.{ext}"
            os.replace(tmp, self.path(job_id, "in", name))
            self.db.execute("INSERT OR REPLACE INTO takes VALUES(?,?,?,?,?,?)",
                            (job_id, page, take, "in/" + name, sha256, size))
            self._touch()

    def record_take(self, job_id, page, take, file, sha256, size):
        with self.lock:
            self.db.execute("INSERT OR REPLACE INTO takes VALUES(?,?,?,?,?,?)",
                            (job_id, page, take, file, sha256, size))
            self._touch()

    def set_verdict(self, job_id, item, verdict, note, owner, said):
        with self.lock:
            if verdict:
                self.db.execute("INSERT OR REPLACE INTO verdicts VALUES(?,?,?,?,?,?,?)",
                                (job_id, item, verdict, note, owner, json.dumps(said, sort_keys=True),
                                 time.time()))
            else:
                self.db.execute("DELETE FROM verdicts WHERE job=? AND item=?", (job_id, item))
            self._touch()

    def verdicts(self, job_id):
        with self.lock:
            return {r["item"]: {"verdict": r["verdict"], "note": r["note"]} for r in self.db.execute(
                "SELECT item, verdict, note FROM verdicts WHERE job=?", (job_id,))}

    def verdict_summary(self, owner):
        """Per reason code how many items that carried it were found right or wrong.
        Verdicts outlive their jobs: they are what the risk numbers can be fitted on."""
        with self.lock:
            rows = self.db.execute("SELECT verdict, said FROM verdicts WHERE owner=?", (owner,)).fetchall()
        by_code = {}
        for r in rows:
            for code in json.loads(r["said"])["codes"]:
                entry = by_code.setdefault(code, {"ok": 0, "wrong": 0})
                entry[r["verdict"]] += 1
        return {"verdicts": len(rows), "by_reason": dict(sorted(by_code.items()))}

    def delete(self, job_id):
        with self.lock:
            for table, col in (("jobs", "id"), ("stages", "job"), ("takes", "job")):
                self.db.execute(f"DELETE FROM {table} WHERE {col}=?", (job_id,))
            self._touch()
        shutil.rmtree(self.path(job_id), ignore_errors=True)

    def wait(self, version, seconds):
        """Block until something changed after `version`, at most `seconds`."""
        with self.changed:
            if self.version == version:
                self.changed.wait(timeout=seconds)
            return self.version


class Orchestrator:
    """Runs queued jobs, at most cfg.max_jobs at a time, each in its own thread."""

    def __init__(self, cfg, store):
        self.cfg, self.store = cfg, store
        self.cancel = {}                      # job id -> Event
        self.threads = {}
        self.stopping = threading.Event()
        self.thread = threading.Thread(target=self._loop, name="orchestrator", daemon=True)

    def start(self):
        # jobs that were running when the service stopped start again; every stage
        # skips what already exists
        with self.store.lock:
            for row in self.store.db.execute("SELECT id FROM jobs WHERE state='running'").fetchall():
                self.store.set_state(row["id"], "queued")
        self.purge()
        self.thread.start()

    def stop(self):
        self.stopping.set()
        for ev in list(self.cancel.values()):
            ev.set()
        with self.store.changed:
            self.store.changed.notify_all()
        self.thread.join(timeout=60)
        for t in list(self.threads.values()):
            t.join(timeout=60)

    def purge(self):
        limit = time.time() - self.cfg.keep_days * 86400
        with self.store.lock:
            old = [r["id"] for r in self.store.db.execute(
                "SELECT id FROM jobs WHERE updated<? AND state NOT IN ('queued','running')",
                (limit,)).fetchall()]
        for job_id in old:
            self.store.delete(job_id)

    def cancel_job(self, job_id):
        ev = self.cancel.get(job_id)
        if ev:
            ev.set()
        t = self.threads.get(job_id)
        if t:
            t.join(timeout=120)

    def _loop(self):
        last_purge = time.time()
        while not self.stopping.is_set():
            with self.store.lock:
                self.threads = {k: t for k, t in self.threads.items() if t.is_alive()}
                free = self.cfg.max_jobs - len(self.threads)
                rows = self.store.db.execute(
                    "SELECT id FROM jobs WHERE state='queued' ORDER BY updated, id").fetchall()
                for row in rows[:max(0, free)]:
                    job_id = row["id"]
                    self.cancel[job_id] = threading.Event()
                    self.store.set_state(job_id, "running")
                    t = threading.Thread(target=self._run, args=(job_id,), name=f"job-{job_id}",
                                         daemon=True)
                    self.threads[job_id] = t
                    t.start()
                version = self.store.version
            if time.time() - last_purge > 3600:
                self.purge()
                last_purge = time.time()
            self.store.wait(version, 5)

    def _run(self, job_id):
        cancel = self.cancel[job_id]
        try:
            warnings = Pipeline(self.cfg, self.store, job_id, cancel).run()
            if cancel.is_set():
                # stopped by a restart of the service: run again next time
                self.store.set_state(job_id, "queued" if self.stopping.is_set() else "cancelled")
            else:
                self.store.set_state(job_id, "done", warnings=warnings)
        except JobError as e:
            self.store.set_state(job_id, "failed", str(e))
        except Exception as e:                      # a bug: keep the service running
            self.store.set_state(job_id, "failed", f"internal error: {type(e).__name__}: {e}")
        finally:
            self.cancel.pop(job_id, None)


class Pipeline:
    """The stages of one job (DESIGN.md "Pipeline"; milestone 1 has ingest, read,
    assemble, engrave and review)."""

    def __init__(self, cfg, store, job_id, cancel):
        self.cfg, self.store, self.id, self.cancel = cfg, store, job_id, cancel
        self.dir = store.path(job_id)
        self.problems = []
        self.versions = {}

    def stage(self, name, engine, args, items, creates=(), stage_name=None):
        """Run one engine over the items; returns {item: error}."""
        shown = stage_name or name
        self.store.set_stage(self.id, shown, "running", 0, len(items))
        st = runner.Stage(name, engine, args, items, creates)
        errors = runner.run_stage(
            self.cfg, self.dir, st, self.cancel,
            lambda done, total: self.store.set_stage(self.id, shown, "running", done, total))
        if self.cancel.is_set():
            self.store.set_stage(self.id, shown, "cancelled", 0, len(items))
            raise _Cancelled()
        self.versions.setdefault(engine, runner.engine_version(self.cfg, engine, self.dir, name))
        self.store.set_stage(self.id, shown, "failed" if errors else "done",
                             len(items) - len(errors), len(items),
                             "; ".join(f"{i}: {e}" for i, e in sorted(errors.items()))[:2000])
        return errors

    def run(self):
        try:
            return self._run()
        except _Cancelled:
            return 0

    def _files(self, sub, pattern):
        return sorted(os.path.relpath(p, self.dir)
                      for p in glob.glob(os.path.join(self.dir, sub, pattern)))

    def _run(self):
        job = self.store.get(self.id)
        for name in STAGES:
            self.store.set_stage(self.id, name, "waiting")
        # ---- pdf: its pages become pages with one take each
        pdf = os.path.join(self.dir, "in", "doc.pdf")
        if os.path.exists(pdf) and not os.path.exists(pdf + ".ok"):
            for old in self._files("in", "pdfpage-*.png"):
                os.remove(os.path.join(self.dir, old))
            err = self.stage("pdf", "pdftoppm", ["-r", "300", "-gray", "-png", "{}", "in/pdfpage"],
                             ["in/doc.pdf"])
            pages = self._files("in", "pdfpage-*.png")
            if err or not pages:
                raise JobError("the PDF could not be turned into page images: "
                               + (err.get("in/doc.pdf") or "no pages"))
            if len(pages) > self.cfg.max_pages:
                raise JobError(f"the PDF has {len(pages)} pages, the limit is {self.cfg.max_pages}")
            for n, page in enumerate(pages, 1):
                dst = os.path.join(self.dir, "in", f"p{n:03d}-t1.png")
                os.replace(os.path.join(self.dir, page), dst)
                with open(dst, "rb") as f:
                    data = f.read()
                self.store.record_take(self.id, n, 1, f"in/p{n:03d}-t1.png",
                                       hashlib.sha256(data).hexdigest(), len(data))
            open(pdf + ".ok", "w").close()
            job = self.store.get(self.id)
        else:
            self.store.set_stage(self.id, "pdf", "skipped")
        # ---- ingest: every upload -> page/<same name>.png
        uploads = [f for f in self._files("in", "p[0-9][0-9][0-9]-t[0-9].*") if TAKE.search(f)]
        if not uploads:
            raise JobError("the job has no page images")
        bad = self.stage("ingest", "omrpipe", ["ingest", "{}", "page/{stem}.png"], uploads,
                         ["page/{stem}.png"])
        for item, err in sorted(bad.items()):
            m = TAKE.search(item)
            self.problems.append({"code": "image.unreadable", "page": int(m[1]), "take": int(m[2]),
                                  "detail": f"the upload could not be decoded ({err})"})
        # ---- read: homr reads every page image whole
        pages = self._files("page", "p[0-9][0-9][0-9]-t[0-9].png")
        if not pages:
            raise JobError("none of the uploads is an image the service can read")
        homr_options = HOMR_OPTIONS + (["--line-starts"] if self.cfg.carry else [])
        bad = self.stage("read", "homr", ["--no-title"] + homr_options + ["{}"], pages,
                         ["page/{stem}.musicxml", "page/{stem}.layout.json"])
        for item, err in sorted(bad.items()):
            m = TAKE.search(item)
            self.problems.append({"code": "engine.failed", "page": int(m[1]), "take": int(m[2]),
                                  "detail": f"homr could not read this take ({err})"})
        # ---- text: lyrics, title and part names of every page that was read
        read_ok = [p for p in pages if os.path.exists(os.path.join(self.dir, p[:-4] + ".layout.json"))]
        language = job["options"].get("language") or "deu"
        if language != "none" and read_ok:
            bad = self.stage("text", "omrpipe", ["text", "{}", "--lang", language], read_ok,
                             ["page/{stem}.text.json"])
            for item, err in sorted(bad.items()):
                m = TAKE.search(item)
                self.problems.append({"code": "engine.failed", "page": int(m[1]), "take": int(m[2]),
                                      "detail": f"the text of this take could not be read ({err})"})
        else:
            self.store.set_stage(self.id, "text", "skipped")
        # ---- second: another reader looks at the carrier take of every page
        firsts = {}
        for p in read_ok:
            firsts.setdefault(int(TAKE.search(p)[1]), p)
        if "audiveris" in self.cfg.engines and firsts:
            bad = self.stage("second", "audiveris", ["-export", "-save", "-output", "aud", "--", "{}"],
                             sorted(firsts.values()), ["aud/{stem}.omr"])
            for item, err in sorted(bad.items()):
                self.problems.append({"code": "engine.failed", "page": int(TAKE.search(item)[1]),
                                      "detail": f"the second reader could not read this page ({err})"})
        else:
            self.store.set_stage(self.id, "second", "skipped")
        # ---- job.json: what assemble and review work from
        sha = {(t["page"], t["take"]): t["sha256"] for t in job["takes"]}
        by_page = {}
        for up in uploads:
            m = TAKE.search(up)
            page, take, stem = int(m[1]), int(m[2]), os.path.splitext(os.path.basename(up))[0]
            entry = {"take": take, "upload": up, "sha256": sha.get((page, take)),
                     "image": f"page/{stem}.png"}
            if os.path.exists(os.path.join(self.dir, "page", stem + ".musicxml")):
                entry["reading"] = f"page/{stem}.musicxml"
                entry["layout"] = f"page/{stem}.layout.json"
                if os.path.exists(os.path.join(self.dir, "page", stem + ".text.json")):
                    entry["text"] = f"page/{stem}.text.json"
                second = self._files("aud", stem + "*.mxl")
                if second:
                    entry["second"], entry["second_engine"] = second, "Audiveris"
            by_page.setdefault(page, []).append(entry)
        spec = {k: job["options"].get(k) for k in OPTION_KEYS}
        spec["pages"] = [{"page": p, "takes": by_page[p]} for p in sorted(by_page)]
        spec["problems"] = self.problems
        if self.cfg.variant_stage:
            # where the stage cannot run, the first review says why (its summary)
            why = map_variants.skip_reason(self.cfg)
            spec["variant_stage"] = {"ran": False, "reason": "skipped: " + why} if why else {"ran": False}
        if not any("reading" in t for p in spec["pages"] for t in p["takes"]):
            raise JobError("no page could be read; see the stage errors")
        self._write_json("job.json", spec)
        # ---- assemble, engrave, review: cheap, so always from scratch
        shutil.rmtree(os.path.join(self.dir, "out"), ignore_errors=True)
        os.makedirs(os.path.join(self.dir, "out"))
        if self.cfg.carry:
            self._carry(spec)
        err = self.stage("assemble", "omrpipe", ["assemble", "--job", "{dir}"], ["job.json"],
                         ["out/score.musicxml"])
        if err:
            raise JobError("the score could not be assembled: " + err["job.json"])
        # ---- check: the detector looks at every bar of the reading on its page image
        if "e11-check" in self.cfg.engines:
            err = self.stage("check", "e11-check",
                             checker.task_args(self.dir, self.cfg.threads),
                             ["out/manifest.json"], ["out/check.json"])
            if err:
                spec["problems"] = self.problems = self.problems + [{
                    "code": "engine.failed",
                    "detail": "the checker failed (" + "; ".join(sorted(err.values()))
                              + "); every bar stays unverified"}]
                self._write_json("job.json", spec)
        else:
            self.store.set_stage(self.id, "check", "skipped")
        # ---- reader: the map reader's word on every bar, and the staffs homr did not read
        if "e11-reader" in self.cfg.engines:
            err = self.stage("reader", "e11-reader", map_reader.task_args(self.dir, self.cfg.threads),
                             ["out/manifest.json"], ["out/reader.json"])
            if err:
                spec["problems"] = self.problems = self.problems + [{
                    "code": "engine.failed",
                    "detail": "the map reader failed (" + "; ".join(sorted(err.values()))
                              + "); no bar has its word"}]
                self._write_json("job.json", spec)
        else:
            self.store.set_stage(self.id, "reader", "skipped")
        # the whole score and, where the pages hold several pieces, each piece
        scores = ["out/score.musicxml"] + self._files("out", "piece-[0-9]*.musicxml")
        err = self.stage("musicxml2ly", "musicxml2ly",
                         ["--no-stem-directions", "--output={path_stem}.ly", "{}"],
                         scores, ["{path_stem}.ly"], stage_name="engrave")
        if not err:
            # voices.ly is the hand-style file assemble writes where it can
            err = self.stage("lilypond", "lilypond", ["-o", "{path_stem}", "{}"],
                             [s[:-9] + ".ly" for s in scores] + self._files("out", "voices.ly"),
                             ["{path_stem}.pdf"], stage_name="engrave")
        if err:
            spec["problems"] = self.problems = self.problems + [{
                "code": "engine.failed",
                "detail": "the LilyPond conversion failed (" + "; ".join(sorted(err.values()))
                          + "); score.musicxml is complete, score.ly or score.pdf is missing"}]
            self._write_json("job.json", spec)
        self._write_json("engines.json", self.versions)
        err = self.stage("review", "omrpipe", ["review", "--job", "{dir}"], ["job.json"],
                         ["out/review.json", "out/provenance.json"])
        if not err:
            err = self.stage("pack", "omrpipe", ["pack", "--job", "{dir}"], ["job.json"],
                             ["out/result.zip"], stage_name="review")
        if err:
            raise JobError("the review list could not be written: " + err["job.json"])
        if self.cfg.variant_stage:
            self._variants(spec)
        return len(self.problems)

    def _carry(self, spec):
        """[server] carry = yes (omrpipe/carry.py): clef and key carried across systems and
        pages where the print does not repeat them. out/carry.json gets the mark of every
        line without clef (assemble puts it on the line's bars, the map readers read with it
        or leave the bars open), and the pages whose first system continues the page before
        are read a second time with their carry-in file, shown as part of the stage "read".
        A page homr fails on the second time keeps its first reading; its lines stay marked,
        so their bars stand on the carried clef for the readers and differ from the reading."""
        out = map_carry.run(self.dir)
        items = (out or {}).get("reread_images") or []
        if not items:
            self._carry_note(spec, out)
            return
        first = {}
        for item in items:
            stem = os.path.join(self.dir, item[:-4])
            first[item] = [p for p in sorted(glob.glob(glob.escape(stem) + ".*"))
                           if p.endswith((".musicxml", ".layout.json"))]
            for path in first[item]:
                os.replace(path, path + ".first")
        bad = dict.fromkeys(items, "not read")       # what holds if the stage does not come back
        try:
            bad = self.stage("carry", "homr", ["--no-title"] + HOMR_OPTIONS
                             + ["--line-starts", "--carry-in", "{path_stem}.carry.json", "{}"], items,
                             ["page/{stem}.musicxml", "page/{stem}.layout.json"], stage_name="read")
        finally:
            # a take without a second reading (failed, or the job was cancelled) keeps its first
            for item in items:
                if item in bad:
                    stem = os.path.join(self.dir, item[:-4])
                    for path in glob.glob(glob.escape(stem) + ".*"):
                        if path.endswith((".musicxml", ".layout.json")):
                            os.remove(path)
                    for path in first[item]:
                        os.replace(path + ".first", path)
                else:
                    for path in first[item]:
                        os.remove(path + ".first")
        for item in sorted(bad):
            m = TAKE.search(item)
            self.problems.append({"code": "engine.failed", "page": int(m[1]), "take": int(m[2]),
                                  "detail": "homr could not read this take a second time with the "
                                            f"clefs of the page before ({bad[item]}); the first "
                                            "reading is used"})
        if bad:
            spec["problems"] = self.problems
        self._carry_note(spec, map_carry.run(self.dir))

    def _carry_note(self, spec, out):
        """job.json "carry": what the stage did, or why it did nothing. out: carry.run()'s
        word (None: no layout has line starts)."""
        if out is None:
            spec["carry"] = {"ran": False, "reason": "homr wrote no line starts into its layouts "
                                                     "(it needs its clef/key model, --clef-key-model)"}
        else:
            c = out["counts"]
            # the pages whose reading stands on what the page before left them with
            given = sorted({p["page"] for p in out["pages"]
                            if p["carry_in"] and p["image"] not in out["reread_images"]})
            spec["carry"] = {"ran": True, "lines": c["lines"], "carried": c["carried"],
                             "carried_across_pages": c["carried_across_pages"],
                             "none": c["none"], "doubt": c["doubt"], "read_with_carry_in": given}
        self._write_json("job.json", spec)

    def _variants(self, spec):
        """The variant stage (on by default, [server] variant_stage; omrpipe/variants.py):
        on pages where the first review marks variant_min_marked bars or more (default 5),
        the systems holding a bar from variant_pre on read again by homr and the map reader
        from transformed images, their words in out/variants.json, then review again with
        the re-scoring model (variant_risk_model, default the packaged one). Shown under
        the stage "review". Skipped where an engine is missing; a failure leaves the first
        review as it is; either way job.json "variant_stage" says why."""
        if spec.get("variant_stage", {}).get("reason"):
            return
        res = map_variants.run_stage(self.dir, self.cfg,
                                     lambda *a: self.stage(*a, stage_name="review"), HOMR_OPTIONS,
                                     min_marked=self.cfg.variant_min_marked)
        if not res["ran"] and res.get("nothing_to_do"):
            spec["variant_stage"] = res          # no page qualifies: the first review stands
            return
        if not res["ran"]:
            spec["variant_stage"] = res
            spec["problems"] = self.problems = self.problems + [{
                "code": "variants.failed", "detail": f"variant stage: {res['reason']}; the first review stands"}]
            self._write_json("job.json", spec)
            return
        spec["variant_stage"], spec["risk_model"] = res, res["model"]
        self._write_json("job.json", spec)
        err = self.stage("review", "omrpipe", ["review", "--job", "{dir}"], ["job.json"],
                         ["out/review.json", "out/provenance.json"])
        if err:
            map_variants.restore_first(self.dir)
            spec["variant_stage"] = {"ran": False, "reason": "the second review failed ("
                                     + "; ".join(sorted(err.values())) + ")"}
            spec.pop("risk_model", None)
            spec["problems"] = self.problems = self.problems + [{
                "code": "variants.failed", "detail": f"variant stage: {spec['variant_stage']['reason']}; "
                                                     "the first review stands"}]
            self._write_json("job.json", spec)
            # provenance and the archive of the first review
            err = self.stage("review-again", "omrpipe", ["review", "--job", "{dir}"], ["job.json"],
                             ["out/provenance.json"], stage_name="review")
        if not err:
            err = self.stage("pack", "omrpipe", ["pack", "--job", "{dir}"], ["job.json"],
                             ["out/result.zip"], stage_name="review")
        if err:
            raise JobError("the review list could not be written: " + "; ".join(sorted(err.values())))

    def _write_json(self, name, obj):
        tmp = os.path.join(self.dir, name + ".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(obj, f, indent=1, sort_keys=True, ensure_ascii=False)
            f.write("\n")
        os.replace(tmp, os.path.join(self.dir, name))


class _Cancelled(Exception):
    pass
