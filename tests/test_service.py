"""End-to-end tests of the service with stand-in engines (no OMR models needed)."""
import io
import json
import os
import sys
import tempfile
import textwrap
import threading
import time
import unittest
import urllib.error
import urllib.request
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from omrsvc import jobs, runner, server  # noqa: E402
from omrsvc.config import Config  # noqa: E402

try:
    from PIL import Image
except ImportError:                                  # pragma: no cover
    Image = None

TOKEN_A = "token-of-alice-0123456789"
TOKEN_B = "token-of-bob-0123456789ab"

READING = """<?xml version="1.0"?><score-partwise version="4.0"><part-list>
<score-part id="P1"><part-name>Piano</part-name></score-part></part-list><part id="P1">
<measure number="1"><attributes><divisions>2</divisions><key><fifths>-2</fifths></key>
<time><beats>3</beats><beat-type>4</beat-type></time><staves>2</staves>
<clef number="1"><sign>G</sign><line>2</line></clef><clef number="2"><sign>F</sign><line>4</line></clef>
</attributes>
<note><pitch><step>F</step><octave>4</octave></pitch><duration>6</duration><voice>1</voice><type>half</type><dot/><staff>1</staff><!-- imgpos: 100, 50 --></note>
<backup><duration>6</duration></backup>
<note><pitch><step>D</step><octave>4</octave></pitch><duration>6</duration><voice>2</voice><type>half</type><dot/><staff>1</staff><!-- imgpos: 100, 70 --></note>
<backup><duration>6</duration></backup>
<note><pitch><step>B</step><alter>-1</alter><octave>2</octave></pitch><duration>6</duration><voice>5</voice><type>half</type><dot/><staff>2</staff><!-- imgpos: 100, 150 --></note>
</measure></part></score-partwise>
"""

FAKE_HOMR = """
import os, sys
page = sys.argv[-1]
with open(os.environ["FAKE_CALLS"], "a") as f:
    f.write(page + "\\n")
with open(page, "rb") as f:
    f.seek(0, 2); size = f.tell()
if size > 2000:                      # the test's "unreadable" page is a bigger image
    sys.exit("No staffs found")
with open(os.environ["FAKE_READING"]) as f:
    reading = f.read()
stem = os.path.splitext(page)[0]
with open(stem + ".musicxml", "w") as f:
    f.write(reading)
with open(stem + ".layout.json", "w") as f:
    f.write('{"version": 1, "systems": [], "sections": [{"file": "%s.musicxml", "systems": []}]}'
            % os.path.basename(stem))
"""
FAKE_M2L = """
import sys
out = [a.split("=", 1)[1] for a in sys.argv if a.startswith("--output=")][0]
with open(sys.argv[-1]) as f, open(out, "w") as g:
    g.write("% converted\\n" + str(len(f.read())) + "\\n")
"""
FAKE_LILY = """
import sys
out = sys.argv[sys.argv.index("-o") + 1]
with open(sys.argv[-1]) as f, open(out + ".pdf", "w") as g:
    g.write("%PDF-fake " + f.read())
"""


def png(width=40, height=30):
    buf = io.BytesIO()
    Image.new("L", (width, height), 255).save(buf, format="PNG")
    return buf.getvalue()


def noisy_png():
    """An image whose PNG is larger than the stand-in homr accepts."""
    im = Image.new("L", (200, 200))
    seed, data = 1, []
    for _ in range(200 * 200):                      # a small generator: no pattern to compress
        seed = (seed * 1103515245 + 12345) % 2 ** 31
        data.append(seed >> 16 & 255)
    im.putdata(data)
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    return buf.getvalue()


@unittest.skipIf(Image is None, "needs PIL for the ingest stage")
class Service(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        t = self.tmp.name
        for name, body in (("homr.py", FAKE_HOMR), ("m2l.py", FAKE_M2L), ("lily.py", FAKE_LILY)):
            with open(os.path.join(t, name), "w") as f:
                f.write(textwrap.dedent(body))
        with open(os.path.join(t, "reading.musicxml"), "w") as f:
            f.write(READING)
        self.calls = os.path.join(t, "calls")
        os.environ["FAKE_CALLS"] = self.calls
        os.environ["FAKE_READING"] = os.path.join(t, "reading.musicxml")
        py = sys.executable
        self.conf = os.path.join(t, "omr-service.conf")
        with open(self.conf, "w") as f:
            f.write(textwrap.dedent(f"""
                [server]
                port = 0
                data = {t}/data
                max_image_mb = 1
                source_date_epoch = 1700000000
                [users]
                alice = {TOKEN_A}
                bob = {TOKEN_B}
                [engine omrpipe]
                local = env PYTHONPATH={ROOT} {py} -m omrpipe
                version = {py} -c "print('omrpipe-test')"
                [engine homr]
                local = {py} {t}/homr.py
                version = {py} -c "print('fake-homr-1')"
                [engine musicxml2ly]
                local = {py} {t}/m2l.py
                [engine lilypond]
                local = {py} {t}/lily.py
                [engine pdftoppm]
                local = false
            """))
        self.start()

    def start(self):
        self.srv = server.Server(Config(self.conf))
        self.srv.start()
        self.base = f"http://127.0.0.1:{self.srv.server_address[1]}"
        self.thread = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.stop)

    def stop(self):
        if self.srv:
            self.srv.shutdown()
            self.srv.stop()
            self.thread.join()
            self.srv = None

    def call(self, method, path, body=None, token=TOKEN_A, raw=False):
        data = body if raw else (json.dumps(body).encode() if body is not None else None)
        req = urllib.request.Request(self.base + path, data=data, method=method)
        if token:
            req.add_header("Authorization", "Bearer " + token)
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                payload = r.read()
                status = r.status
        except urllib.error.HTTPError as e:
            payload, status = e.read(), e.code
        if raw is None:
            return status, payload
        try:
            return status, json.loads(payload)
        except ValueError:
            return status, payload

    def finish(self, job_id, token=TOKEN_A):
        deadline = time.time() + 60
        while time.time() < deadline:
            status, job = self.call("GET", f"/v1/jobs/{job_id}?wait=5", token=token)
            if job["state"] not in jobs.ACTIVE:
                return job
        self.fail("the job did not finish")

    def run_job(self, pages, **options):
        _, r = self.call("POST", "/v1/jobs", options)
        for (page, take), data in sorted(pages.items()):
            status, _ = self.call("PUT", f"/v1/jobs/{r['id']}/pages/{page}/takes/{take}", data, raw=True)
            self.assertEqual(status, 201)
        status, _ = self.call("POST", f"/v1/jobs/{r['id']}/start")
        self.assertEqual(status, 202)
        return self.finish(r["id"])

    def test_tokens_and_health(self):
        self.assertEqual(self.call("GET", "/v1/health", token=None)[0], 200)
        self.assertEqual(self.call("GET", "/v1/info", token=None)[0], 401)
        self.assertEqual(self.call("GET", "/v1/info", token="wrong-token-wrong-token")[0], 401)
        status, info = self.call("GET", "/v1/info")
        self.assertEqual((status, info["user"]), (200, "alice"))
        status, page = self.call("GET", "/", token=None, raw=None)
        self.assertEqual(status, 200)
        self.assertIn(b"omr-service", page)
        self.assertEqual(self.call("GET", "/../config.py", token=None)[0], 404)

    def test_a_job_from_upload_to_result(self):
        job = self.run_job({(1, 1): png()}, title="Test", layout="choir", part_names=["Frauen", "Männer"])
        self.assertEqual((job["state"], job["error"], job["warnings"]), ("done", "", 0))
        self.assertEqual([s["state"] for s in job["stages"]],
                         ["skipped", "done", "done", "done", "skipped", "done", "done"])
        self.assertEqual(job["outputs"], ["bars.json", "manifest.json", "provenance.json", "result.zip",
                                          "review.json", "score.json", "score.ly", "score.musicxml",
                                          "score.pdf"])
        status, review = self.call("GET", f"/v1/jobs/{job['id']}/review.json")
        self.assertEqual(status, 200)
        bars = [i for i in review["items"] if i["kind"] == "bar"]
        self.assertEqual([(i["part"], i["bar"], i["part_name"]) for i in bars],
                         [("P1", 1, "Frauen"), ("P2", 1, "Männer")])
        self.assertTrue(all(i["risk"] is None and i["reasons"][0]["code"] == "vote.unverified"
                            for i in bars))
        self.assertEqual(bars[0]["bbox"], [100, 50, 100, 70])
        status, xml = self.call("GET", f"/v1/jobs/{job['id']}/score.musicxml", raw=None)
        self.assertIn(b"<part-name>Frauen</part-name>", xml)
        status, prov = self.call("GET", f"/v1/jobs/{job['id']}/provenance.json")
        self.assertEqual(prov["engines"]["homr"], "fake-homr-1")
        self.assertEqual(len(prov["inputs"][0]["sha256"]), 64)
        self.assertNotIn(self.tmp.name, json.dumps(prov) + json.dumps(review))

    def test_the_same_input_gives_the_same_bytes(self):
        a = self.run_job({(1, 1): png()}, title="Same", layout="choir")
        time.sleep(1.1)
        b = self.run_job({(1, 1): png()}, title="Same", layout="choir")
        za = self.call("GET", f"/v1/jobs/{a['id']}/result.zip", raw=None)[1]
        zb = self.call("GET", f"/v1/jobs/{b['id']}/result.zip", raw=None)[1]
        self.assertEqual(za, zb)
        with zipfile.ZipFile(io.BytesIO(za)) as z:
            self.assertEqual(z.namelist(), ["score.musicxml", "score.ly", "score.pdf",
                                            "review.json", "provenance.json", "score.json"])

    def test_a_page_the_engine_cannot_read_is_reported_not_dropped(self):
        job = self.run_job({(1, 1): png(), (2, 1): noisy_png()})
        self.assertEqual((job["state"], job["warnings"]), ("done", 1))
        self.assertEqual(job["stages"][2]["state"], "failed")
        _, review = self.call("GET", f"/v1/jobs/{job['id']}/review.json")
        codes = [(i["kind"], i.get("page"), i["reasons"][0]["code"]) for i in review["items"][:2]]
        self.assertIn(("page", 2, "engine.failed"), codes)
        self.assertEqual(review["summary"]["pages_read"], 1)
        self.assertEqual(review["summary"]["pages"], 2)

    def test_a_second_take_is_read_and_reported_as_unused(self):
        job = self.run_job({(1, 1): png(), (1, 2): png(41, 30)})
        _, review = self.call("GET", f"/v1/jobs/{job['id']}/review.json")
        self.assertEqual(review["summary"]["takes_not_used"], 1)
        with open(self.calls) as f:
            self.assertEqual(len(f.read().split()), 2)

    def test_running_again_reads_no_page_twice(self):
        job = self.run_job({(1, 1): png()})
        self.assertEqual(self.call("POST", f"/v1/jobs/{job['id']}/start")[0], 202)
        self.assertEqual(self.finish(job["id"])["state"], "done")
        with open(self.calls) as f:
            self.assertEqual(len(f.read().split()), 1)
        # a new upload of the same page is read again
        self.call("PUT", f"/v1/jobs/{job['id']}/pages/1/takes/1", png(42, 30), raw=True)
        self.call("POST", f"/v1/jobs/{job['id']}/start")
        self.finish(job["id"])
        with open(self.calls) as f:
            self.assertEqual(len(f.read().split()), 2)

    def test_uploads_that_are_refused(self):
        _, r = self.call("POST", "/v1/jobs", {})
        put = lambda path, data: self.call("PUT", f"/v1/jobs/{r['id']}/{path}", data, raw=True)[0]
        self.assertEqual(put("pages/1/takes/1", b"<html>not an image</html>"), 415)
        self.assertEqual(put("pdf", png()), 415)
        self.assertEqual(put("pages/1/takes/1", b"\x89PNG\r\n\x1a\n" + b"0" * (2 ** 20 + 10)), 413)
        self.assertEqual(put("pages/0/takes/1", png()), 400)
        self.assertEqual(put("pages/1/takes/9", png()), 400)
        self.assertEqual(self.call("POST", f"/v1/jobs/{r['id']}/start")[0], 409)   # no pages
        self.assertEqual(self.call("POST", "/v1/jobs", {"layout": "orchestra"})[0], 400)
        self.assertEqual(os.listdir(self.srv.store.path(r["id"], "in")), [])

    def test_a_broken_image_fails_the_job_with_a_reason(self):
        job = self.run_job({(1, 1): b"\x89PNG\r\n\x1a\n" + b"garbage"})
        self.assertEqual(job["state"], "failed")
        self.assertIn("none of the uploads", job["error"])

    def test_jobs_belong_to_their_owner(self):
        _, r = self.call("POST", "/v1/jobs", {})
        self.assertEqual(self.call("GET", f"/v1/jobs/{r['id']}", token=TOKEN_B)[0], 404)
        self.assertEqual(self.call("DELETE", f"/v1/jobs/{r['id']}", token=TOKEN_B)[0], 404)
        self.assertEqual(self.call("GET", "/v1/jobs", token=TOKEN_B)[1]["jobs"], [])
        self.assertEqual(self.call("DELETE", f"/v1/jobs/{r['id']}")[0], 200)
        self.assertFalse(os.path.exists(self.srv.store.path(r["id"])))

    def test_a_job_interrupted_by_a_restart_runs_again(self):
        _, r = self.call("POST", "/v1/jobs", {})
        self.call("PUT", f"/v1/jobs/{r['id']}/pages/1/takes/1", png(), raw=True)
        self.stop()
        store = jobs.Store(Config(self.conf))
        store.set_state(r["id"], "running")          # as left behind by a killed service
        store.db.close()
        self.start()
        self.assertEqual(self.finish(r["id"])["state"], "done")


class Runner(unittest.TestCase):
    def test_templates(self):
        self.assertEqual(runner.expand("{dir}/{stem}.musicxml", "page/p001-t1.png"),
                         "page/p001-t1.musicxml")
        self.assertEqual(runner.expand("--job {dir} {name} {ext} {}", "job.json"),
                         "--job . job.json .json job.json")


if __name__ == "__main__":
    unittest.main()
