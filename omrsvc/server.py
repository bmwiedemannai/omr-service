"""The HTTP API and the static web UI.

  GET    /v1/health                              no token needed
  GET    /v1/info                                limits, engines, version
  POST   /v1/jobs                                {"title", "layout", "part_names"} -> {"id"}
  GET    /v1/jobs                                the caller's jobs
  PUT    /v1/jobs/<id>/pages/<p>/takes/<t>       one image as the raw request body
  PUT    /v1/jobs/<id>/pdf                       a PDF; its pages become pages 1..n
  PUT    /v1/jobs/<id>/options                   change title, layout, part names
  POST   /v1/jobs/<id>/start                     start, or run again after changes
  GET    /v1/jobs/<id>[?wait=S&version=V]        state and progress; long-poll
  GET    /v1/jobs/<id>/<output file>             result.zip, score.musicxml, score.ly,
                                                 score.pdf, review.json, provenance.json,
                                                 score.json (what was inferred: parts,
                                                 systems, joins), voices.ly and voices.pdf
                                                 (the score as a hand-style LilyPond file,
                                                 where it can be written that way)
  GET    /v1/jobs/<id>/review/<item id>.png      the place of a review item on the page
  GET    /v1/jobs/<id>/layout                    what was found on the pages, for drawing:
                                                 systems, staffs, parts, joins, bar boxes
  GET    /v1/jobs/<id>/score.pdf?view=1          a PDF to look at in the browser (without
                                                 ?view=1 it is saved); also voices.pdf, piece-N.pdf
  GET    /v1/jobs/<id>/pages/<p>/takes/<t>/preview.jpg
                                                 the page image, at most 1600 pixels a side
  POST   /v1/jobs/<id>/review/<item id>          {"verdict": "ok" | "wrong" | "", "note"}
  GET    /v1/jobs/<id>/verdicts                  the verdicts given in this job
  GET    /v1/verdicts                            all own verdicts by reason: how often a
                                                 reason was on a bar found wrong
  DELETE /v1/jobs/<id>                           cancel and remove

Every call except /v1/health needs `Authorization: Bearer <token>` or the cookie the
UI's login sets. A job is visible to its owner only.
"""
import hashlib
import hmac
import json
import mimetypes
import os
import re
import sys
import threading
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

from omrpipe import VERSION, fix
from omrpipe.ingest import sniff

from . import jobs

STATIC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")
OUTPUTS = {"result.zip": "application/zip", "score.musicxml": "application/vnd.recordare.musicxml+xml",
           "score.ly": "text/x-lilypond; charset=utf-8", "score.pdf": "application/pdf",
           "review.json": "application/json", "provenance.json": "application/json",
           "score.json": "application/json", "voices.ly": "text/x-lilypond; charset=utf-8",
           "voices.pdf": "application/pdf"}
VEROVIO = "verovio-toolkit-wasm.js"       # in static/vendor/, put there by `make verovio`
EXT = {"jpeg": "jpg", "png": "png", "tiff": "tif"}
# the files of out/ a job's `outputs` names: those this server hands out
SERVED = lambda name: name in OUTPUTS or bool(PIECE.fullmatch(name))
PIECE = re.compile(r"piece-\d+\.(musicxml|ly|pdf)")
PIECE_TYPES = {"musicxml": OUTPUTS["score.musicxml"], "ly": OUTPUTS["score.ly"], "pdf": OUTPUTS["score.pdf"]}
LANGUAGE = re.compile(r"none|[a-z_]{3,12}(\+[a-z_]{3,12}){0,3}")
DRAIN_LIMIT = 512 * 2 ** 20      # a refused body up to this size is read and dropped
PREVIEW = re.compile(r"pages/(\d{1,3})/takes/(\d)/preview\.jpg")
PREVIEW_SIDE = 1600              # the longest side of a page preview, in pixels
PREVIEW_LOCK = threading.Lock()  # one page image is decoded at a time
OVER = ("done", "failed", "skipped")


class Refused(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


class Handler(BaseHTTPRequestHandler):
    server_version = "omr-service/" + VERSION
    protocol_version = "HTTP/1.1"

    # the server object carries cfg, store, orchestrator
    def log_message(self, fmt, *args):
        if self.server.verbose:
            sys.stderr.write("%s %s\n" % (self.address_string(), fmt % args))

    # ---- plumbing -------------------------------------------------------------
    def _send(self, status, body=b"", ctype="application/json", headers=()):
        if isinstance(body, (dict, list)):
            body = (json.dumps(body, sort_keys=True, ensure_ascii=False) + "\n").encode()
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for k, v in headers:
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _file(self, path, ctype, download=None, inline=None, keep=False):
        size = os.path.getsize(path)
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(size))
        # keep: a file that is the same for everyone and changes with an installation only
        self.send_header("Cache-Control", "public, max-age=86400" if keep else "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        if inline:
            self.send_header("Content-Disposition", f'inline; filename="{inline}"')
        elif download:
            self.send_header("Content-Disposition", f'attachment; filename="{download}"')
        self.end_headers()
        with open(path, "rb") as f:
            while block := f.read(1 << 16):
                self.wfile.write(block)

    def _user(self):
        token = ""
        auth = self.headers.get("Authorization", "")
        if auth.startswith("Bearer "):
            token = auth[7:].strip()
        else:
            m = re.search(r"(?:^|;\s*)omr_token=([^;]+)", self.headers.get("Cookie", ""))
            if m:
                token = m[1]
        for known, name in self.server.cfg.users.items():
            if hmac.compare_digest(known.encode(), token.encode()):
                return name
        raise Refused(401, "a valid token is needed")

    def _read(self, n):
        """Read up to n bytes of the request body, keeping count of what is left."""
        block = self.rfile.read(min(n, self._left))
        self._left -= len(block)
        return block

    def _drain(self):
        """Read and drop the rest of a refused request's body, so that the client gets
        the answer instead of a broken connection. Very large bodies are not read."""
        if self._left > DRAIN_LIMIT:
            self.close_connection = True
            return
        while self._left:
            if not self._read(1 << 16):
                self.close_connection = True
                return

    def _json(self, limit=65536):
        n = self._left
        if n > limit:
            raise Refused(413, "request body too large")
        try:
            data = json.loads(self._read(n) or b"{}")
        except ValueError:
            raise Refused(400, "the request body is not JSON")
        if not isinstance(data, dict):
            raise Refused(400, "the request body must be a JSON object")
        return data

    def _job(self, job_id, user):
        job = self.server.store.get(int(job_id))
        if job is None or job["owner"] != user:
            raise Refused(404, "no such job")        # do not tell other users it exists
        return job

    def _options(self, data, base=None):
        opts = dict(base or {"title": "", "layout": "asis", "part_names": [], "joins": {},
                             "split_pieces": True, "language": "deu", "fixes": {}})
        if "title" in data:
            if not isinstance(data["title"], str) or len(data["title"]) > 200:
                raise Refused(400, "title must be a string of at most 200 characters")
            opts["title"] = data["title"].strip()
        if "layout" in data:
            if data["layout"] not in jobs.LAYOUTS:
                raise Refused(400, f"layout must be one of {', '.join(jobs.LAYOUTS)}")
            opts["layout"] = data["layout"]
        if "part_names" in data:
            names = data["part_names"]
            if not isinstance(names, list) or len(names) > 40 or \
                    not all(isinstance(n, str) and len(n) <= 80 for n in names):
                raise Refused(400, "part_names must be a list of short strings")
            opts["part_names"] = [n.strip() for n in names]
        if "language" in data:
            if not isinstance(data["language"], str) or not LANGUAGE.fullmatch(data["language"]):
                raise Refused(400, 'language must be a Tesseract language such as "deu", '
                                   '"deu+ita", or "none" to read no text')
            opts["language"] = data["language"]
        if "split_pieces" in data:
            if not isinstance(data["split_pieces"], bool):
                raise Refused(400, "split_pieces must be true or false")
            opts["split_pieces"] = data["split_pieces"]
        if "fixes" in data:
            fixes = data["fixes"]
            if not isinstance(fixes, dict) or len(fixes) > 500 or not all(
                    re.fullmatch(r"P\d{1,2}:\d{1,4}", k) and isinstance(v, str) and 0 < len(v) <= 500
                    for k, v in fixes.items()):
                raise Refused(400, 'fixes must look like {"P2:5": "F3/1 A3/1 C4/1 | F3/1 F3/1 F3/1"}: '
                                   "part and bar -> the bar written out")
            for key, text in sorted(fixes.items()):
                try:
                    fix.parse(text)
                except ValueError as e:
                    raise Refused(400, f"fixes, {key}: {e}") from None
            opts["fixes"] = fixes
        if "joins" in data:
            joins = data["joins"]
            if not isinstance(joins, dict) or len(joins) > 100 or not all(
                    k.isdigit() and isinstance(v, list) and len(v) <= 40
                    and all(isinstance(x, int) and 0 <= x < 40 for x in v) for k, v in joins.items()):
                raise Refused(400, 'joins must look like {"5": [0, 2]}: bar -> parts of the staffs')
            opts["joins"] = joins
        return opts

    def _dispatch(self):
        url = urlsplit(self.path)
        path, query = url.path, parse_qs(url.query)
        method = self.command
        length = self.headers.get("Content-Length") or "0"
        self._left = int(length) if length.isdigit() else 0
        try:
            if path == "/v1/health" and method == "GET":
                return self._send(200, {"ok": True, "version": VERSION})
            if not path.startswith("/v1/"):
                return self._static(path, method)
            user = self._user()
            m = re.fullmatch(r"/v1/jobs(?:/(\d+)(?:/(.+))?)?", path)
            if path == "/v1/info" and method == "GET":
                return self._info(user)
            if path == "/v1/verdicts" and method == "GET":
                return self._send(200, self.server.store.verdict_summary(user))
            if not m:
                raise Refused(404, "no such resource")
            job_id, rest = m.groups()
            if job_id is None:
                if method == "POST":
                    job = self.server.store.create(user, self._options(self._json()))
                    return self._send(201, {"id": job})
                if method == "GET":
                    rows = self.server.store.list(user)
                    for r in rows:
                        r["options"] = json.loads(r["options"])
                    return self._send(200, {"jobs": rows})
                raise Refused(405, "method not allowed")
            job = self._job(job_id, user)
            if rest is None:
                if method == "GET":
                    return self._status(job, query)
                if method == "DELETE":
                    self.server.orchestrator.cancel_job(job["id"])
                    self.server.store.delete(job["id"])
                    return self._send(200, {"deleted": job["id"]})
                raise Refused(405, "method not allowed")
            if method == "PUT":
                tm = re.fullmatch(r"pages/(\d{1,3})/takes/(\d)", rest)
                if tm:
                    return self._upload(job, int(tm[1]), int(tm[2]))
                if rest == "pdf":
                    return self._upload(job, None, None)
                if rest == "options":
                    self._editable(job)
                    self.server.store.set_options(job["id"], self._options(self._json(), job["options"]))
                    return self._send(200, {"ok": True})
            vm = re.fullmatch(r"review/(r\d{4})", rest)
            if method == "POST" and vm:
                return self._verdict(job, vm[1])
            if method == "GET" and rest == "verdicts":
                return self._verdicts(job)
            if method == "POST" and rest == "start":
                self._editable(job)
                if not job["takes"] and not os.path.exists(
                        self.server.store.path(job["id"], "in", "doc.pdf")):
                    raise Refused(409, "the job has no pages yet")
                self.server.store.set_state(job["id"], "queued")
                return self._send(202, {"id": job["id"], "state": "queued"})
            if method == "GET" and re.fullmatch(r"review/r\d{4}\.png", rest):
                p = self.server.store.path(job["id"], "out", rest)
                if job["state"] in jobs.ACTIVE or not os.path.exists(p):
                    raise Refused(404, "no such image")
                return self._file(p, "image/png")
            if method == "GET" and rest == "layout":
                return self._send(200, self._layout(job))
            if method == "GET" and PREVIEW.fullmatch(rest):
                return self._preview(job, *map(int, PREVIEW.fullmatch(rest).groups()))
            if method == "GET" and PIECE.fullmatch(rest):
                p = self.server.store.path(job["id"], "out", rest)
                if job["state"] in jobs.ACTIVE or not os.path.exists(p):
                    raise Refused(404, f"{rest} is not there")
                return self._file(p, PIECE_TYPES[rest.rsplit(".", 1)[1]], rest,
                                  inline=rest if self._view(rest, query) else None)
            if method == "GET" and rest in OUTPUTS:
                p = self.server.store.path(job["id"], "out", rest)
                if job["state"] in jobs.ACTIVE or not os.path.exists(p):
                    raise Refused(404, f"{rest} is not there (job state: {job['state']})")
                return self._file(p, OUTPUTS[rest], None if rest.endswith(".json") else rest,
                                  inline=rest if self._view(rest, query) else None)
            raise Refused(404, "no such resource")
        except Refused as e:
            self._drain()
            return self._send(e.status, {"error": str(e)})
        finally:
            self._drain()        # a body nobody read must not be taken for the next request

    def _verdicts(self, job):
        """The verdicts of this job by the ids of the list as it is now. A verdict
        about something the list no longer has (a bar since written out by hand) is
        kept for the count per reason and reported as `elsewhere`."""
        stored = self.server.store.verdicts(job["id"])
        review = self._load(job, "out", "review.json") if job["state"] not in jobs.ACTIVE else None
        ids = {i.get("key", i["id"]): i["id"] for i in (review or {}).get("items", [])}
        return self._send(200, {"verdicts": {ids[k]: v for k, v in sorted(stored.items()) if k in ids},
                                "elsewhere": sum(1 for k in stored if k not in ids)})

    def _verdict(self, job, item_id):
        """Store what the user found when looking at a review item. With the verdict
        goes what the list said about the item (kind, reasons, risk), so that the
        verdicts can later show which reasons are worth how much, even when the job
        is gone."""
        data = self._json()
        verdict, note = data.get("verdict", ""), data.get("note", "")
        if verdict not in ("ok", "wrong", "") or not isinstance(note, str) or len(note) > 500:
            raise Refused(400, 'verdict must be "ok", "wrong" or "" (to take it back), note a short text')
        review = self._load(job, "out", "review.json") if job["state"] not in jobs.ACTIVE else None
        item = next((i for i in (review or {}).get("items", []) if i["id"] == item_id), None)
        if item is None:
            raise Refused(404, "no such review item")
        said = {"kind": item["kind"], "risk": item.get("risk"),
                "codes": sorted({r["code"] for r in item["reasons"]})}
        # stored under what the item is about, so that it stays with its bar when the
        # job runs again and the list is numbered anew
        self.server.store.set_verdict(job["id"], item.get("key", item_id), verdict, note,
                                      job["owner"], said)
        return self._send(200, {"id": item_id, "verdict": verdict})

    def _editable(self, job):
        if job["state"] in jobs.ACTIVE:
            raise Refused(409, "the job is running; wait for it or delete it")

    @staticmethod
    def _view(name, query):
        """?view=1 on a PDF: show it in the browser instead of saving it."""
        return name.endswith(".pdf") and query.get("view", ["0"])[0] == "1"

    def _info(self, user):
        cfg = self.server.cfg
        self._send(200, {
            "version": VERSION, "user": user, "source": cfg.source_url,
            "limits": {"image_mb": cfg.max_image // 2 ** 20, "pdf_mb": cfg.max_pdf // 2 ** 20,
                       "pages": cfg.max_pages, "takes_per_page": cfg.max_takes},
            "layouts": list(jobs.LAYOUTS), "stages": list(jobs.STAGES),
            # the score view needs the Verovio toolkit next to the page (`make verovio`)
            "score_view": "vendor/" + VEROVIO if os.path.isfile(os.path.join(STATIC, "vendor", VEROVIO))
                          else None,
            "engines": {name: e.run for name, e in sorted(cfg.engines.items())}})

    def _status(self, job, query):
        store = self.server.store
        wait = min(float(query.get("wait", ["0"])[0] or 0), 60.0)
        if wait > 0 and job["state"] in jobs.ACTIVE:
            version = int(query.get("version", [str(store.version)])[0])
            store.wait(version, wait)
            job = store.get(job["id"]) or job
        job["version"] = store.version
        self._send(200, job)

    def _stage_over(self, job, name):
        """True if the files of this stage are complete: nothing writes them now."""
        return job["state"] not in jobs.ACTIVE or any(
            s["name"] == name and s["state"] in OVER for s in job["stages"])

    def _load(self, job, *parts):
        """A JSON file of the job, or None if it is not there (or not whole yet)."""
        try:
            with open(self.server.store.path(job["id"], *parts), encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            return None
        return data if isinstance(data, dict) else None

    def _layout(self, job):
        """What the reader found on every page and what the service made of it, in
        pixels of the page image: enough to draw it over the page preview.
          parts   the names of the parts, top to bottom ([] before the score exists)
          joins   score.json "joins": where the number of staffs changes
          pages   [{page, take, width, height, preview, systems: [{section, staffs:
                  [{top, bottom}]}]}]; top and bottom are the outer lines of a staff
                  as points [x, y]; preview is the path of the image below this job
          bars    [{part, bar, page, system, staff, bbox}] for every bar on a page
        While a job runs, only what its finished stages left is listed."""
        store, done = self.server.store, job["state"] not in jobs.ACTIVE
        score = (self._load(job, "out", "score.json") if done else None) or {}
        report = (self._load(job, "out", "bars.json") if done else None) or {}
        carrier = {p.get("page"): p.get("take") for p in score.get("pages", [])}
        pages = []
        for page in sorted({t["page"] for t in job["takes"]}):
            takes = [t["take"] for t in job["takes"] if t["page"] == page]
            stems = {t: f"p{page:03d}-t{t}" for t in takes}
            read = self._stage_over(job, "read")
            take = carrier.get(page) if carrier.get(page) in takes else next(
                (t for t in takes if read and os.path.exists(
                    store.path(job["id"], "page", stems[t] + ".layout.json"))), takes[0])
            entry = {"page": page, "take": take, "width": None, "height": None,
                     "preview": None, "systems": []}
            size = _png_size(store.path(job["id"], "page", stems[take] + ".png")) \
                if self._stage_over(job, "ingest") else None
            if size:
                entry["width"], entry["height"] = size
                entry["preview"] = f"pages/{page}/takes/{take}/preview.jpg"
            lay = (self._load(job, "page", stems[take] + ".layout.json") if read else None) or {}
            section = {i: n for n, s in enumerate(lay.get("sections", []), 1)
                       for i in s.get("systems", [])}
            for i, system in enumerate(lay.get("systems", [])):
                staffs = [{"top": _thin(s["lines"][0]), "bottom": _thin(s["lines"][-1])}
                          for s in system.get("staffs", []) if s.get("lines")]
                entry["systems"].append({"section": section.get(i, 1), "staffs": staffs})
            pages.append(entry)
        keys = ("part", "bar", "page", "system", "staff", "bbox")
        return {"parts": report.get("parts", []), "joins": score.get("joins", []), "pages": pages,
                "bars": [{k: r.get(k) for k in keys} for r in report.get("bars", [])
                         if r.get("bbox") and r.get("shown", True)]}

    def _preview(self, job, page, take):
        """The page image small enough for a browser: page/<stem>.preview.jpg. Until the
        pipeline writes that file, it is made here on first use, if Pillow is there."""
        store, stem = self.server.store, f"p{page:03d}-t{take}"
        src = store.path(job["id"], "page", stem + ".png")
        dst = store.path(job["id"], "page", stem + ".preview.jpg")
        if not self._stage_over(job, "ingest") or not os.path.exists(src):
            raise Refused(404, "no such page image (yet)")
        with PREVIEW_LOCK:
            try:
                if not os.path.exists(dst) or os.path.getmtime(dst) < os.path.getmtime(src):
                    _make_preview(src, dst)
            except ImportError:
                raise Refused(404, "no preview: this host cannot scale images (no Pillow)")
            except (OSError, ValueError, SyntaxError) as e:
                raise Refused(404, f"no preview: the page image cannot be read ({e})")
        return self._file(dst, "image/jpeg")

    def _upload(self, job, page, take):
        """Stream the body to a file in the job directory, then decide by its first
        bytes what it is. Nothing is decoded here; that happens in the ingest stage."""
        cfg, store = self.server.cfg, self.server.store
        self._editable(job)
        pdf = page is None
        limit = cfg.max_pdf if pdf else cfg.max_image
        length = self.headers.get("Content-Length")
        if length is None or not length.isdigit():
            raise Refused(411, "Content-Length is needed")
        length = int(length)
        if length == 0:
            raise Refused(400, "empty upload")
        if length > limit:
            raise Refused(413, f"the upload is larger than {limit // 2 ** 20} MB")
        if not pdf:
            if not 1 <= page <= cfg.max_pages:
                raise Refused(400, f"page must be 1..{cfg.max_pages}")
            if not 1 <= take <= cfg.max_takes:
                raise Refused(400, f"take must be 1..{cfg.max_takes}")
        tmp = store.path(job["id"], "in", f".upload-{threading.get_ident()}")
        digest, left, head = hashlib.sha256(), length, b""
        try:
            with open(tmp, "wb") as f:
                while left:
                    block = self._read(min(left, 1 << 16))
                    if not block:
                        raise Refused(400, "the upload ended early")
                    if len(head) < 16:
                        head += block[:16 - len(head)]
                    digest.update(block)
                    f.write(block)
                    left -= len(block)
            kind = sniff(head)
            if pdf:
                if kind != "pdf":
                    raise Refused(415, "this is not a PDF file")
                with store.lock:
                    for old in os.listdir(store.path(job["id"], "in")):
                        if not old.startswith(".upload-"):
                            os.remove(store.path(job["id"], "in", old))
                    for old in os.listdir(store.path(job["id"], "page")):
                        os.remove(store.path(job["id"], "page", old))
                    store.db.execute("DELETE FROM takes WHERE job=?", (job["id"],))
                    os.replace(tmp, store.path(job["id"], "in", "doc.pdf"))
                return self._send(201, {"pdf": True, "sha256": digest.hexdigest(), "size": length})
            if kind not in EXT:
                raise Refused(415, "this is not a JPEG, PNG or TIFF image")
            store.add_take(job["id"], page, take, EXT[kind], digest.hexdigest(), length, tmp)
            return self._send(201, {"page": page, "take": take, "sha256": digest.hexdigest(),
                                    "size": length})
        finally:
            if os.path.exists(tmp):
                os.remove(tmp)

    def _static(self, path, method):
        cfg = self.server.cfg
        if path == "/login" and method == "POST":
            token = self._json().get("token", "")
            if not any(hmac.compare_digest(k.encode(), str(token).encode()) for k in cfg.users):
                raise Refused(401, "unknown token")
            return self._send(200, {"ok": True}, headers=[
                ("Set-Cookie", f"omr_token={token}; Path=/; HttpOnly; SameSite=Strict")])
        if path == "/logout" and method == "POST":
            return self._send(200, {"ok": True}, headers=[
                ("Set-Cookie", "omr_token=; Path=/; HttpOnly; SameSite=Strict; Max-Age=0")])
        if method != "GET":
            raise Refused(405, "method not allowed")
        name = "index.html" if path in ("/", "") else path.lstrip("/")
        full = os.path.normpath(os.path.join(STATIC, name))
        if not full.startswith(STATIC + os.sep) or not os.path.isfile(full):
            raise Refused(404, "not found")
        ctype = mimetypes.guess_type(full)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype.endswith("javascript"):
            ctype += "; charset=utf-8"
        return self._file(full, ctype, keep=name.startswith("vendor/"))

    do_GET = do_POST = do_PUT = do_DELETE = _dispatch


def _png_size(path):
    """(width, height) from the header of a PNG file, or None."""
    try:
        with open(path, "rb") as f:
            head = f.read(24)
    except OSError:
        return None
    if len(head) < 24 or sniff(head) != "png" or head[12:16] != b"IHDR":
        return None
    return int.from_bytes(head[16:20], "big"), int.from_bytes(head[20:24], "big")


def _thin(line, most=12):
    """A staff line as at most `most` + 1 points [x, y], its two ends among them."""
    step = max(1, -(-len(line) // most))
    points = line[::step]
    if (len(line) - 1) % step:
        points = points + line[-1:]
    return [[round(x), round(y)] for x, y in points]


def _make_preview(src, dst):
    """Scale a page image down to a JPEG. Pillow is imported here, so the service
    itself runs without it; this is a pipeline step and belongs in omrpipe."""
    from PIL import Image
    with Image.open(src, formats=["PNG"]) as im:
        im = im.convert("L" if im.mode in ("1", "L", "I;16", "I") else "RGB")
        im.thumbnail((PREVIEW_SIDE, PREVIEW_SIDE))
        im.save(dst + ".tmp", format="JPEG", quality=70, optimize=True)
    os.replace(dst + ".tmp", dst)


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    # a proxy in front sends the images of a page at once, each on its own connection;
    # of such a burst the default of 5 waiting connections drops what comes too early
    request_queue_size = 128

    def __init__(self, cfg, verbose=False):
        super().__init__((cfg.bind, cfg.port), Handler)
        self.cfg, self.verbose = cfg, verbose
        self.store = jobs.Store(cfg, SERVED)
        self.orchestrator = jobs.Orchestrator(cfg, self.store)

    def start(self):
        self.orchestrator.start()

    def stop(self):
        self.orchestrator.stop()
        self.server_close()
        self.store.db.close()


def main(argv=None):
    import argparse
    import signal

    from .config import Config
    ap = argparse.ArgumentParser(prog="omr-service", description="the omr-service web service")
    own = os.path.expanduser("~/.config/omr-service/omr-service.conf")
    ap.add_argument("-c", "--config", default=os.environ.get(
        "OMR_SERVICE_CONFIG", own if os.path.exists(own) else "/etc/omr-service/omr-service.conf"),
        help="default: $OMR_SERVICE_CONFIG, else ~/.config/omr-service/omr-service.conf if it "
             "is there, else /etc/omr-service/omr-service.conf")
    ap.add_argument("-v", "--verbose", action="store_true", help="log every request")
    ap.add_argument("--new-token", metavar="NAME",
                    help="make a token for a new user, print it and exit; it is kept in the "
                         "users_file of the configuration and works at once, also while the "
                         "service runs")
    ap.add_argument("--version", action="version", version=f"omr-service {VERSION}")
    a = ap.parse_args(argv)
    try:
        cfg = Config(a.config, need_users=not a.new_token)
        if a.new_token:
            print(cfg.new_token(a.new_token))
            return 0
    except (OSError, ValueError, KeyError) as e:
        sys.exit(f"omr-service: {a.config}: {e}")
    server = Server(cfg, a.verbose)
    server.start()

    def quit_(signum, frame):
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, quit_)
    print(f"omr-service {VERSION} on http://{cfg.bind}:{server.server_address[1]}/ , data in {cfg.data}",
          file=sys.stderr)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.stop()
    return 0
