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
        options.setdefault("language", "none")       # no text reader needed for these tests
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
        self.assertEqual(info["stages"], jobs.STAGES)               # the UI shows them before a job starts
        status, page = self.call("GET", "/", token=None, raw=None)
        self.assertEqual(status, 200)
        self.assertIn(b"omr-service", page)
        self.assertEqual(self.call("GET", "/../config.py", token=None)[0], 404)

    def test_a_job_from_upload_to_result(self):
        job = self.run_job({(1, 1): png()}, title="Test", layout="choir", part_names=["Frauen", "Männer"])
        self.assertEqual((job["state"], job["error"], job["warnings"]), ("done", "", 0))
        self.assertEqual([s["state"] for s in job["stages"]],
                         ["skipped", "done", "done", "skipped", "skipped", "done", "skipped", "skipped",
                          "done", "done"])
        self.assertEqual(job["outputs"], ["provenance.json", "result.zip", "review.json", "score.json",
                                          "score.ly", "score.musicxml", "score.pdf", "voices.ly",
                                          "voices.pdf"])
        for name in job["outputs"]:                       # every file named can be fetched
            self.assertEqual(self.call("GET", f"/v1/jobs/{job['id']}/{name}", raw=None)[0], 200, name)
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
                                            "voices.ly", "voices.pdf", "review.json",
                                            "provenance.json", "score.json"])

    def test_a_page_the_engine_cannot_read_is_reported_not_dropped(self):
        job = self.run_job({(1, 1): png(), (2, 1): noisy_png()})
        self.assertEqual((job["state"], job["warnings"]), ("done", 1))
        self.assertEqual(job["stages"][2]["state"], "failed")
        _, review = self.call("GET", f"/v1/jobs/{job['id']}/review.json")
        codes = [(i["kind"], i.get("page"), i["reasons"][0]["code"]) for i in review["items"][:2]]
        self.assertIn(("page", 2, "engine.failed"), codes)
        self.assertEqual(review["summary"]["pages_read"], 1)
        self.assertEqual(review["summary"]["pages"], 2)

    def test_a_second_take_is_read_and_held_against_the_first(self):
        job = self.run_job({(1, 1): png(), (1, 2): png(41, 30)})
        _, review = self.call("GET", f"/v1/jobs/{job['id']}/review.json")
        self.assertEqual((review["summary"]["takes"], review["summary"]["takes_not_compared"]), (2, 0))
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

    def test_verdicts_are_kept_with_what_the_list_said_and_outlive_the_job(self):
        job = self.run_job({(1, 1): png()}, layout="choir")["id"]
        post = lambda item, body, token=TOKEN_A: self.call("POST", f"/v1/jobs/{job}/review/{item}", body, token=token)
        self.assertEqual(post("r0001", {"verdict": "wrong", "note": "an octave off"})[0], 200)
        self.assertEqual(post("r0002", {"verdict": "ok"})[0], 200)
        self.assertEqual(post("r0002", {"verdict": "maybe"})[0], 400)
        self.assertEqual(post("r0999", {"verdict": "ok"})[0], 404)
        self.assertEqual(post("r0001", {"verdict": "ok"}, TOKEN_B)[0], 404)
        self.assertEqual(self.call("GET", f"/v1/jobs/{job}/verdicts")[1],
                         {"verdicts": {"r0001": {"verdict": "wrong", "note": "an octave off"},
                                       "r0002": {"verdict": "ok", "note": ""}}, "elsewhere": 0})
        # the job runs again with bar 1 of part 1 written out: the list is numbered anew,
        # the verdict on the other part's bar stays with that bar
        _, before = self.call("GET", f"/v1/jobs/{job}/review.json")
        about = {i["id"]: (i.get("part"), i.get("bar")) for i in before["items"]}
        self.assertEqual((about["r0001"], about["r0002"]), (("P1", 1), ("P2", 1)))
        self.call("PUT", f"/v1/jobs/{job}/options", {"fixes": {"P1:1": "C5/3 | A4/3"}})
        self.call("POST", f"/v1/jobs/{job}/start")
        self.finish(job)
        _, after = self.call("GET", f"/v1/jobs/{job}/review.json")
        self.assertEqual([(i["id"], i.get("part"), i.get("bar")) for i in after["items"]], [("r0001", "P2", 1)])
        self.assertEqual(self.call("GET", f"/v1/jobs/{job}/verdicts")[1],
                         {"verdicts": {"r0001": {"verdict": "ok", "note": ""}}, "elsewhere": 1})
        self.assertEqual(post("r0001", {"verdict": ""})[0], 200)            # taken back
        self.assertEqual(self.call("GET", f"/v1/jobs/{job}/verdicts")[1], {"verdicts": {}, "elsewhere": 1})
        self.assertEqual(self.call("DELETE", f"/v1/jobs/{job}")[0], 200)
        _, summary = self.call("GET", "/v1/verdicts")
        self.assertEqual(summary, {"verdicts": 1, "by_reason": {"vote.unverified": {"ok": 0, "wrong": 1}}})
        self.assertEqual(self.call("GET", "/v1/verdicts", token=TOKEN_B)[1]["verdicts"], 0)

    def test_a_correction_is_an_option_and_running_again_applies_it(self):
        job = self.run_job({(1, 1): png()}, layout="choir")["id"]
        put = lambda body: self.call("PUT", f"/v1/jobs/{job}/options", body)[0]
        self.assertEqual(put({"fixes": {"P1:1": 5}}), 400)
        self.assertEqual(put({"fixes": {"bar 1": "C4/1"}}), 400)
        self.assertEqual(put({"fixes": {"P1:1": "C4/1/0"}}), 400)
        self.assertEqual(put({"fixes": {"P1:1": "H4/1"}}), 400)
        self.assertEqual(put({"fixes": {"P1:1": "C5/3 | A4/3"}}), 200)
        self.call("POST", f"/v1/jobs/{job}/start")
        self.assertEqual(self.finish(job)["state"], "done")
        _, review = self.call("GET", f"/v1/jobs/{job}/review.json")
        self.assertEqual(review["summary"]["fixed_by_hand"], 1)
        self.assertEqual([(i["part"], i["bar"]) for i in review["items"] if i["kind"] == "bar"], [("P2", 1)])
        _, prov = self.call("GET", f"/v1/jobs/{job}/provenance.json")
        self.assertEqual(prov["options"]["fixes"], {"P1:1": "C5/3 | A4/3"})

    def headers(self, path, token=TOKEN_A):
        req = urllib.request.Request(self.base + path)
        if token:
            req.add_header("Authorization", "Bearer " + token)
        with urllib.request.urlopen(req, timeout=60) as r:
            r.read()
            return r.headers

    def test_a_pdf_is_saved_or_shown_in_the_browser(self):
        done = self.run_job({(1, 1): png()})
        job, pdfs = done["id"], [n for n in done["outputs"] if n.endswith(".pdf")]
        self.assertIn("score.pdf", pdfs)
        for name in pdfs:
            self.assertEqual(self.headers(f"/v1/jobs/{job}/{name}")["Content-Disposition"],
                             f'attachment; filename="{name}"')
            shown = self.headers(f"/v1/jobs/{job}/{name}?view=1")
            self.assertEqual((shown["Content-Disposition"], shown["Content-Type"]),
                             (f'inline; filename="{name}"', "application/pdf"))
        # only a PDF is shown; anything else is saved as before
        self.assertEqual(self.headers(f"/v1/jobs/{job}/score.ly?view=1")["Content-Disposition"],
                         'attachment; filename="score.ly"')

    def test_the_score_view_is_offered_where_its_toolkit_is_installed(self):
        from unittest import mock
        with tempfile.TemporaryDirectory() as static:
            with open(os.path.join(static, "index.html"), "w") as f:
                f.write("<!doctype html>")
            with mock.patch.object(server, "STATIC", static):
                self.assertIsNone(self.call("GET", "/v1/info")[1]["score_view"])
                self.assertEqual(self.call("GET", "/vendor/" + server.VEROVIO, token=None)[0], 404)
                os.mkdir(os.path.join(static, "vendor"))
                with open(os.path.join(static, "vendor", server.VEROVIO), "w") as f:
                    f.write("var verovio = {};")
                self.assertEqual(self.call("GET", "/v1/info")[1]["score_view"], "vendor/" + server.VEROVIO)
                got = self.headers("/vendor/" + server.VEROVIO, token=None)
                self.assertEqual(got["Cache-Control"], "public, max-age=86400")
                self.assertIn("javascript", got["Content-Type"])
                self.assertEqual(self.headers("/", token=None)["Cache-Control"], "no-store")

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

    # ---- what the web UI draws: the layout and the page preview ---------------------
    LAYOUT = {"version": 1, "sections": [{"file": "p001-t1.musicxml", "systems": [0]},
                                         {"file": "p001-t1.2.musicxml", "systems": [1]}],
              "systems": [
                  {"barlines": [], "staffs": [
                      {"space": 5, "lines": [[[10 + 4 * i, 40 + 5 * n] for i in range(30)] for n in range(5)]},
                      {"space": 5, "lines": [[[10, 140 + 5 * n], [130, 141 + 5 * n]] for n in range(5)]}]},
                  {"barlines": [], "staffs": [
                      {"space": 5, "lines": [[[10, 240 + 5 * n], [130, 240 + 5 * n]] for n in range(5)]}]}]}

    def drawn_job(self):
        """A finished job of one wide page, with a layout that has staffs."""
        job = self.run_job({(1, 1): png(2000, 100)}, layout="choir", part_names=["Frauen", "Männer"])
        self.assertEqual(job["state"], "done")
        with open(self.srv.store.path(job["id"], "page", "p001-t1.layout.json"), "w") as f:
            json.dump(self.LAYOUT, f)
        return job["id"]

    def test_the_layout_says_what_to_draw(self):
        job = self.drawn_job()
        status, lay = self.call("GET", f"/v1/jobs/{job}/layout")
        self.assertEqual(status, 200)
        self.assertEqual(lay["parts"], ["Frauen", "Männer"])
        self.assertEqual(lay["joins"], [])
        self.assertEqual([(b["part"], b["bar"], b["page"], b["bbox"]) for b in lay["bars"]],
                         [(1, 1, 1, [100, 50, 100, 70]), (2, 1, 1, [100, 150, 100, 150])])
        self.assertEqual(sorted(lay["bars"][0]), ["bar", "bbox", "page", "part", "staff", "system"])
        (page,) = lay["pages"]
        self.assertEqual({k: v for k, v in page.items() if k != "systems"},
                         {"page": 1, "take": 1, "width": 2000, "height": 100,
                          "preview": "pages/1/takes/1/preview.jpg"})
        self.assertEqual([(s["section"], len(s["staffs"])) for s in page["systems"]], [(1, 2), (2, 1)])
        first = page["systems"][0]["staffs"][0]
        self.assertLessEqual(len(first["top"]), 13)                 # 30 points thinned out
        self.assertEqual((first["top"][0], first["top"][-1]), ([10, 40], [126, 40]))
        self.assertEqual((first["bottom"][0], first["bottom"][-1]), ([10, 60], [126, 60]))
        self.assertEqual(page["systems"][0]["staffs"][1], {"top": [[10, 140], [130, 141]],
                                                           "bottom": [[10, 160], [130, 161]]})
        # nothing of it tells where the job lives
        self.assertNotIn(self.tmp.name, json.dumps(lay))

    def test_the_page_preview_is_small_and_made_once(self):
        job = self.drawn_job()
        path = self.srv.store.path(job, "page", "p001-t1.preview.jpg")
        self.assertTrue(os.path.exists(path))                       # the ingest stage wrote it
        os.remove(path)                                             # an older job has none: made on demand
        status, jpeg = self.call("GET", f"/v1/jobs/{job}/pages/1/takes/1/preview.jpg", raw=None)
        self.assertEqual((status, jpeg[:3]), (200, b"\xff\xd8\xff"))
        with Image.open(io.BytesIO(jpeg)) as im:
            self.assertEqual(im.size, (1600, 80))
        made = os.stat(path).st_mtime_ns
        self.assertEqual(self.call("GET", f"/v1/jobs/{job}/pages/1/takes/1/preview.jpg", raw=None)[1], jpeg)
        self.assertEqual(os.stat(path).st_mtime_ns, made)
        self.assertEqual(sorted(f for f in os.listdir(os.path.dirname(path)) if "preview" in f),
                         ["p001-t1.preview.jpg"])
        for missing in ("pages/2/takes/1/preview.jpg", "pages/1/takes/2/preview.jpg",
                        "pages/1/takes/1/preview.png", "pages/1/takes/1/../../../preview.jpg"):
            self.assertEqual(self.call("GET", f"/v1/jobs/{job}/{missing}")[0], 404, missing)
        # a new photo of the page: the old preview must not outlive it
        self.assertEqual(self.call("PUT", f"/v1/jobs/{job}/pages/1/takes/1", png(60, 30), raw=True)[0], 201)
        self.assertFalse(os.path.exists(path))
        self.assertEqual(self.call("GET", f"/v1/jobs/{job}/pages/1/takes/1/preview.jpg")[0], 404)
        self.call("POST", f"/v1/jobs/{job}/start")
        self.finish(job)
        _, jpeg = self.call("GET", f"/v1/jobs/{job}/pages/1/takes/1/preview.jpg", raw=None)
        with Image.open(io.BytesIO(jpeg)) as im:
            self.assertEqual(im.size, (60, 30))                     # never made larger

    def test_layout_and_preview_belong_to_the_owner(self):
        job = self.drawn_job()
        for path in ("layout", "pages/1/takes/1/preview.jpg"):
            self.assertEqual(self.call("GET", f"/v1/jobs/{job}/{path}", token=TOKEN_B)[0], 404, path)
            self.assertEqual(self.call("GET", f"/v1/jobs/{job}/{path}", token=None)[0], 401, path)
            self.assertEqual(self.call("PUT", f"/v1/jobs/{job}/{path}", {})[0], 404, path)

    def test_without_pillow_there_is_no_preview_but_a_layout(self):
        from unittest import mock
        job = self.drawn_job()
        os.remove(self.srv.store.path(job, "page", "p001-t1.preview.jpg"))
        with mock.patch.object(server, "_make_preview", side_effect=ImportError("No module named 'PIL'")):
            status, answer = self.call("GET", f"/v1/jobs/{job}/pages/1/takes/1/preview.jpg")
        self.assertEqual(status, 404)
        self.assertIn("no Pillow", answer["error"])
        page = self.call("GET", f"/v1/jobs/{job}/layout")[1]["pages"][0]
        self.assertEqual((page["width"], page["height"], len(page["systems"])), (2000, 100, 2))

    def test_a_running_job_shows_only_what_its_finished_stages_left(self):
        job = self.drawn_job()
        store = self.srv.store
        with open(store.path(job, "page", "p001-t1.layout.json"), "w") as f:
            f.write('{"version": 1, "systems": [{"staffs": [{"lines": [[[1, 2')    # half written
        store.db.execute("UPDATE jobs SET state='running' WHERE id=?", (job,))       # as while it runs
        store.set_stage(job, "read", "running", 0, 1)
        lay = self.call("GET", f"/v1/jobs/{job}/layout")[1]
        self.assertEqual((lay["parts"], lay["bars"], lay["joins"]), ([], [], []))
        self.assertEqual((lay["pages"][0]["width"], lay["pages"][0]["systems"]), (2000, []))
        self.assertEqual(self.call("GET", f"/v1/jobs/{job}/pages/1/takes/1/preview.jpg", raw=None)[0], 200)
        store.set_stage(job, "read", "done", 1, 1)                   # read is over, the file is broken
        self.assertEqual(self.call("GET", f"/v1/jobs/{job}/layout")[1]["pages"][0]["systems"], [])
        store.set_stage(job, "ingest", "running", 0, 1)              # the page image is being written
        page = self.call("GET", f"/v1/jobs/{job}/layout")[1]["pages"][0]
        self.assertEqual((page["width"], page["preview"]), (None, None))
        self.assertEqual(self.call("GET", f"/v1/jobs/{job}/pages/1/takes/1/preview.jpg")[0], 404)
        store.set_state(job, "done")

    def test_a_job_without_pages_has_an_empty_layout(self):
        _, r = self.call("POST", "/v1/jobs", {})
        self.assertEqual(self.call("GET", f"/v1/jobs/{r['id']}/layout"),
                         (200, {"parts": [], "joins": [], "pages": [], "bars": []}))
        self.call("PUT", f"/v1/jobs/{r['id']}/pages/1/takes/1", png(), raw=True)
        page = self.call("GET", f"/v1/jobs/{r['id']}/layout")[1]["pages"][0]       # not ingested yet
        self.assertEqual(page, {"page": 1, "take": 1, "width": None, "height": None,
                                "preview": None, "systems": []})

    def test_a_body_nobody_reads_does_not_break_the_next_request(self):
        import http.client
        conn = http.client.HTTPConnection("127.0.0.1", self.srv.server_address[1], timeout=30)
        self.addCleanup(conn.close)
        head = {"Authorization": "Bearer " + TOKEN_A}
        for method, path in (("POST", "/logout"), ("GET", "/v1/info"), ("GET", "/"), ("DELETE", "/v1/jobs/999")):
            conn.request(method, path, body=b'{"left": "unread"}', headers=head)
            conn.getresponse().read()
            conn.request("GET", "/v1/health")                        # on the same connection
            answer = conn.getresponse()
            self.assertEqual((answer.status, json.loads(answer.read())["ok"]), (200, True), (method, path))

    def test_a_burst_of_connections_waits_for_a_busy_server(self):
        import socket
        self.srv.shutdown()                          # nobody accepts: as busy as a server gets
        conns = []
        self.addCleanup(lambda: [c.close() for c in conns])
        for _ in range(50):                          # a page with 50 images, through a proxy
            conns.append(socket.create_connection(self.srv.server_address, timeout=3))


class Helpers(unittest.TestCase):
    def test_png_size_reads_the_header_only(self):
        head = b"\x89PNG\r\n\x1a\n" + b"\0\0\0\rIHDR" + (3024).to_bytes(4, "big") + (4032).to_bytes(4, "big")
        with tempfile.TemporaryDirectory() as t:
            for name, data in (("a.png", head + b"\x08\x02"), ("short.png", head[:20]),
                               ("b.jpg", b"\xff\xd8\xff" + b"0" * 40)):
                with open(os.path.join(t, name), "wb") as f:
                    f.write(data)
            self.assertEqual(server._png_size(os.path.join(t, "a.png")), (3024, 4032))
            self.assertIsNone(server._png_size(os.path.join(t, "short.png")))
            self.assertIsNone(server._png_size(os.path.join(t, "b.jpg")))
            self.assertIsNone(server._png_size(os.path.join(t, "missing.png")))

    def test_thin_keeps_both_ends(self):
        for n in (1, 2, 12, 13, 14, 25, 62, 500):
            line = [[i + 0.4, 2 * i] for i in range(n)]
            thin = server._thin(line)
            self.assertLessEqual(len(thin), 13, n)
            self.assertEqual((thin[0], thin[-1]), ([0, 0], [round(n - 1 + 0.4), 2 * (n - 1)]), n)
            self.assertEqual(len({tuple(p) for p in thin}), len(thin), n)

    def test_the_service_starts_without_pillow(self):
        import subprocess
        code = ("import sys; sys.modules['PIL'] = None; sys.path.insert(0, sys.argv[1]); "
                "import omrsvc.server, omrsvc.jobs, omrsvc.runner; print('fine')")
        run = subprocess.run([sys.executable, "-W", "error", "-c", code, ROOT], capture_output=True, text=True)
        self.assertEqual((run.returncode, run.stdout.strip(), run.stderr), (0, "fine", ""))


class Runner(unittest.TestCase):
    def test_templates(self):
        self.assertEqual(runner.expand("{dir}/{stem}.musicxml", "page/p001-t1.png"),
                         "page/p001-t1.musicxml")
        self.assertEqual(runner.expand("--job {dir} {name} {ext} {}", "job.json"),
                         "--job . job.json .json job.json")


if __name__ == "__main__":
    unittest.main()
