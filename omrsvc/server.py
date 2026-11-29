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
                                                 systems, joins)
  GET    /v1/jobs/<id>/review/<item id>.png      the place of a review item on the page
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

from omrpipe import VERSION
from omrpipe.ingest import sniff

from . import jobs

STATIC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")
OUTPUTS = {"result.zip": "application/zip", "score.musicxml": "application/vnd.recordare.musicxml+xml",
           "score.ly": "text/x-lilypond; charset=utf-8", "score.pdf": "application/pdf",
           "review.json": "application/json", "provenance.json": "application/json",
           "score.json": "application/json"}
EXT = {"jpeg": "jpg", "png": "png", "tiff": "tif"}
PIECE = re.compile(r"piece-\d+\.(musicxml|ly|pdf)")
PIECE_TYPES = {"musicxml": OUTPUTS["score.musicxml"], "ly": OUTPUTS["score.ly"], "pdf": OUTPUTS["score.pdf"]}
DRAIN_LIMIT = 512 * 2 ** 20      # a refused body up to this size is read and dropped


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

    def _file(self, path, ctype, download=None):
        size = os.path.getsize(path)
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(size))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        if download:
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
                             "split_pieces": True})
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
        if "split_pieces" in data:
            if not isinstance(data["split_pieces"], bool):
                raise Refused(400, "split_pieces must be true or false")
            opts["split_pieces"] = data["split_pieces"]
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
            if method == "GET" and PIECE.fullmatch(rest):
                p = self.server.store.path(job["id"], "out", rest)
                if job["state"] in jobs.ACTIVE or not os.path.exists(p):
                    raise Refused(404, f"{rest} is not there")
                return self._file(p, PIECE_TYPES[rest.rsplit(".", 1)[1]], rest)
            if method == "GET" and rest in OUTPUTS:
                p = self.server.store.path(job["id"], "out", rest)
                if job["state"] in jobs.ACTIVE or not os.path.exists(p):
                    raise Refused(404, f"{rest} is not there (job state: {job['state']})")
                return self._file(p, OUTPUTS[rest], None if rest.endswith(".json") else rest)
            raise Refused(404, "no such resource")
        except Refused as e:
            self._drain()
            return self._send(e.status, {"error": str(e)})

    def _editable(self, job):
        if job["state"] in jobs.ACTIVE:
            raise Refused(409, "the job is running; wait for it or delete it")

    def _info(self, user):
        cfg = self.server.cfg
        self._send(200, {
            "version": VERSION, "user": user, "source": cfg.source_url,
            "limits": {"image_mb": cfg.max_image // 2 ** 20, "pdf_mb": cfg.max_pdf // 2 ** 20,
                       "pages": cfg.max_pages, "takes_per_page": cfg.max_takes},
            "layouts": list(jobs.LAYOUTS),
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
        return self._file(full, ctype)

    do_GET = do_POST = do_PUT = do_DELETE = _dispatch


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, cfg, verbose=False):
        super().__init__((cfg.bind, cfg.port), Handler)
        self.cfg, self.verbose = cfg, verbose
        self.store = jobs.Store(cfg)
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
    ap.add_argument("-c", "--config", default=os.environ.get(
        "OMR_SERVICE_CONFIG", os.path.expanduser("~/.config/omr-service/omr-service.conf")))
    ap.add_argument("-v", "--verbose", action="store_true", help="log every request")
    a = ap.parse_args(argv)
    try:
        cfg = Config(a.config)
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
