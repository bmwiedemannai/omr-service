"""Unit tests for omrpipe work: the manifest of a whole work, truth and score."""
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from omrpipe import work  # noqa: E402

MANIFEST = {
    "version": 1, "work": {"title": "Gloria"},
    "parts": [{"id": "Ob", "name": "Oboe", "clef": "G2"}, {"id": "S", "name": "Soprano", "clef": "G2"},
              {"id": "T", "name": "Tenore", "clef": "G2-8"}],
    "movements": [{"nr": 1, "title": "Gloria in excelsis", "bars": 3}],
    "sources": {
        "scan": {"file": "scan.pdf", "kind": "scan", "movements": {"1": {
            "pages": [4, 6], "staves": ["Ob", None, "S", "T"],
            "page_staves": {"5": [["S", "T"], ["S", "T"]], "6": [["Ob", None, "S", "T"], "skip"]},
            "page_bars": {"4": [2], "6": [1]}}}},
        "a": {"file": "a.pdf", "kind": "born-digital", "movements": {"1": {"pages": [1, 1]}}},
        "b": {"file": "b.pdf", "kind": "born-digital", "movements": {"1": {"pages": [1, 1]}}}}}


def bar(n, notes, risk=0, page=1):
    return {"bar": n, "notes": notes, "page": page, "shown": True, "risk": risk, "marks": []}


class Work(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = os.path.join(self.tmp.name, "work.json")
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump(MANIFEST, f)
        self.work = work.load(self.path)

    def bars(self, source, parts):
        out = os.path.join(work.job_dir(self.work, source, 1), "out")
        os.makedirs(out, exist_ok=True)
        with open(os.path.join(out, "work-bars.json"), "w", encoding="utf-8") as f:
            json.dump(parts, f)

    def test_the_manifest_becomes_job_options_in_job_page_numbers(self):
        staves, bars = work._page_spec(self.work, "scan", 1)
        self.assertEqual(staves, {"1": [[0, None, 1, 2]], "2": [[1, 2], [1, 2]],
                                  "3": [[0, None, 1, 2], "skip"]})
        self.assertEqual(bars, {"1": [2], "3": [1]})
        os.makedirs(os.path.join(work.job_dir(self.work, "scan", 1), "page"))
        work.write_job(self.work, "scan", 1)
        with open(os.path.join(work.job_dir(self.work, "scan", 1), "job.json"), encoding="utf-8") as f:
            job = json.load(f)
        self.assertEqual((job["title"], job["part_names"], job["staves"]["2"]),
                         ("Gloria Gloria in excelsis", ["Oboe", "Soprano", "Tenore"], [[1, 2], [1, 2]]))
        self.assertEqual(job["part_clefs"], ["G2", "G2", "G2-8"])

    def test_the_risk_source_is_the_works_name_not_its_directory(self):
        dirname = os.path.basename(self.tmp.name)
        self.assertEqual(work.risk_source(self.work, "scan"), f"{dirname}/scan")
        self.work["work"]["name"] = "gloria-d"
        self.assertEqual(work.risk_source(self.work, "scan"), "gloria-d/scan")
        self.work["sources"]["scan"]["risk_source"] = "gloria-d/ricordi"
        self.assertEqual(work.risk_source(self.work, "scan"), "gloria-d/ricordi")

    def test_the_reader_is_given_clefs_where_the_systems_of_a_page_are_alike(self):
        self.work["movements"][0].update({"key": 2, "time": "3/4"})
        prefix = work.page_prefix(self.work, "scan", 1)
        self.assertEqual(prefix[1], {"put_in": False, "parts": [{"clef": "G2"}, {}, {"clef": "G2"},
                                                                {"clef": "G2-8"}]})
        self.assertEqual(prefix[2]["parts"], [{"clef": "G2"}, {"clef": "G2-8"}])
        self.assertEqual(prefix[3]["parts"][0], {"clef": "G2"})   # "skip" is no system
        work.write_prefix(self.work, "scan", 1)
        with open(os.path.join(work.job_dir(self.work, "scan", 1), "page", "p002-t1.prefix.json"),
                  encoding="utf-8") as f:
            self.assertEqual(json.load(f), prefix[2])

    def test_no_prefix_without_a_description_of_the_page_and_never_a_key(self):
        self.work["movements"][0].update({"key": -1})
        self.work["sources"]["scan"]["movements"]["1"]["page_staves"]["5"] = [["S", "T"], ["Ob", "S", "T"]]
        self.assertEqual(work.page_prefix(self.work, "a", 1), {})
        prefix = work.page_prefix(self.work, "scan", 1)
        self.assertNotIn(2, prefix)
        self.assertNotIn("key", json.dumps(prefix))

    def test_read_gives_homr_the_prefix_of_pages_that_have_one(self):
        job = work.job_dir(self.work, "scan", 1)
        for d in ("page", "farm", "log"):
            os.makedirs(os.path.join(job, d), exist_ok=True)
        for n in (1, 2, 3):
            open(os.path.join(job, "page", f"p{n:03d}-t1.png"), "wb").close()
        self.work["sources"]["scan"]["movements"]["1"]["page_staves"]["5"] = [["S", "T"], ["Ob", "S", "T"]]
        log = os.path.join(self.tmp.name, "calls")
        fake = os.path.join(self.tmp.name, "farm.sh")
        with open(fake, "w", encoding="utf-8") as f:
            f.write(f'#!/bin/sh\necho "$@" >> {log}\n')
        os.chmod(fake, 0o755)
        os.environ["MUSIC_FARM"] = fake
        try:
            self.assertEqual(work.read(self.work, "scan", 1), 0)
        finally:
            del os.environ["MUSIC_FARM"]
        with open(log, encoding="utf-8") as f:
            calls = f.read().splitlines()
        self.assertEqual(len(calls), 2)
        self.assertIn("--prefix 'page/{stem}.prefix.json'", calls[0])
        self.assertNotIn("--prefix", calls[1])
        with open(os.path.join(job, "farm", "read-prefix.items"), encoding="utf-8") as f:
            self.assertEqual(f.read().split(), ["page/p001-t1.png", "page/p003-t1.png"])
        with open(os.path.join(job, "farm", "read.items"), encoding="utf-8") as f:
            self.assertEqual(f.read().split(), ["page/p002-t1.png"])

    def test_a_placeholder_of_a_page_not_used_is_no_reading_for_the_truth(self):
        placeholder = dict(bar(1, []), marks=["layout.page_not_read"], risk=0.9)
        self.bars("a", {"S": [bar(1, []), bar(2, []), bar(3, [])]})
        self.bars("b", {"S": [placeholder, bar(2, []), bar(3, [])]})
        with contextlib.redirect_stdout(io.StringIO()):
            work.truth(self.work, 1, "a", "b")
        with open(os.path.join(self.tmp.name, "truth", "m01.json"), encoding="utf-8") as f:
            truth = json.load(f)
        self.assertEqual([r["source"] for r in truth["parts"]["S"]], ["open", "agree", "agree"])

    def test_an_unknown_part_in_the_manifest_is_refused(self):
        self.work["sources"]["scan"]["movements"]["1"]["staves"] = ["Ob", "X"]
        with self.assertRaises(SystemExit):
            work._page_spec(self.work, "scan", 1)

    def test_truth_is_where_two_clean_readings_agree_and_score_counts_marks(self):
        g, a = ["0:G4/1"], ["0:A4/1"]
        self.bars("a", {"S": [bar(1, g), bar(2, a), bar(3, g)]})
        self.bars("b", {"S": [bar(1, g), bar(2, g), bar(3, a)]})
        self.bars("scan", {"S": [bar(1, g, 0.3), bar(2, g), bar(3, a, 0.4)]})
        os.makedirs(os.path.join(self.tmp.name, "truth"))
        with open(os.path.join(self.tmp.name, "truth", "m01.settled.json"), "w", encoding="utf-8") as f:
            json.dump({"S": {"3": {"notes": g, "why": "looked at the page"}}}, f)
        with contextlib.redirect_stdout(io.StringIO()):
            work.truth(self.work, 1, "a", "b", also="scan")
            work.score(self.work, "scan", 1)
        with open(os.path.join(self.tmp.name, "truth", "m01.json"), encoding="utf-8") as f:
            truth = json.load(f)
        self.assertEqual([(r["source"], r["notes"]) for r in truth["parts"]["S"]],
                         [("agree", g), ("b+scan", g), ("settled", g)])
        with open(os.path.join(work.job_dir(self.work, "scan", 1), "out", "work-score.json"),
                  encoding="utf-8") as f:
            score = json.load(f)
        self.assertEqual(score["all"], {"bars": 3, "right": 2, "wrong": 1, "wrong_marked": 1,
                                        "right_marked": 1, "no_truth": 0, "not_read": 0})
        self.assertEqual(score["bars_with_notes"]["bars"], 3)
        self.assertEqual([(w["part"], w["bar"], w["marked"]) for w in score["wrong"]], [("S", 3, True)])

    def test_a_source_of_photos_puts_its_images_into_the_job_as_they_are(self):
        for name in ("a.jpg", "b.jpg", "c.JPG"):
            with open(os.path.join(self.tmp.name, name), "wb") as f:
                f.write(name.encode())
        self.work["sources"]["photos"] = {"files": ["a.jpg", "b.jpg", "c.JPG"], "kind": "photo",
                                          "movements": {"1": {"pages": [2, 3]}}}
        work.pages(self.work, "photos", 1)
        into = os.path.join(work.job_dir(self.work, "photos", 1), "in")
        self.assertEqual(sorted(os.listdir(into)), ["p001-t1.jpg", "p002-t1.jpg"])
        with open(os.path.join(into, "p002-t1.jpg"), "rb") as f:
            self.assertEqual(f.read(), b"c.JPG")

    def test_two_voices_on_a_staff_count_a_shared_notehead_once(self):
        from omrpipe import musicxml
        self.work["parts"][1]["voices"] = 2
        note = ("<note><pitch><step>E</step><octave>4</octave></pitch><duration>2</duration>"
                "<voice>{}</voice><type>half</type></note>")
        part = ('<part id="P{}"><measure number="1"><attributes><divisions>1</divisions></attributes>'
                + note.format(1) + "<backup><duration>2</duration></backup>" + note.format(2)
                + "</measure></part>")
        out = os.path.join(work.job_dir(self.work, "scan", 1), "out")
        os.makedirs(out)
        with open(os.path.join(out, "score.musicxml"), "w", encoding="utf-8") as f:
            f.write('<?xml version="1.0"?><score-partwise version="4.0"><part-list>'
                    + "".join(f'<score-part id="P{i}"><part-name>x</part-name></score-part>'
                              for i in (1, 2, 3))
                    + "</part-list>" + "".join(part.format(i) for i in (1, 2, 3)) + "</score-partwise>")
        with open(os.path.join(out, "bars.json"), "w", encoding="utf-8") as f:
            json.dump({"bars": []}, f)
        work.bars(self.work, "scan", 1)
        with open(os.path.join(out, "work-bars.json"), encoding="utf-8") as f:
            got = json.load(f)
        self.assertEqual(got["Ob"][0]["notes"], ["0:E4/2", "0:E4/2"])     # one voice a staff: twice read
        self.assertEqual(got["S"][0]["notes"], ["0:E4/2"])


@unittest.skipUnless(__import__("shutil").which("lilypond"), "needs lilypond")
class LilyPondTruth(unittest.TestCase):
    SONG = r"""\version "2.24.0"
up = \absolute { \key f \major \time 3/4 \partial 4 c'4 | f'2 <a' c''>4 | \tuplet 3/2 { g'8 a' g' } f'2 ~ | f'2. }
low = \absolute { \key f \major \time 3/4 \partial 4 r4 | f'2 f'4 | e'4 c'2 ~ | c'2. }
bass = \relative c { \clef bass \key f \major \time 3/4 \partial 4 c4 | f2 \grace g8 f4 | c2. | f2. }
\score { << \new Staff = "upper" << \new Voice = "s" { \voiceOne \up } \new Voice = "a" { \voiceTwo \low } >>
            \new Lyrics \lyricsto "s" { la la }
            \new Staff = "lower" { \bass } >> \layout {} }
"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.ly = os.path.join(self.tmp.name, "song.ly")
        with open(self.ly, "w", encoding="utf-8") as f:
            f.write(self.SONG)

    def test_lilypond_itself_says_what_the_notes_of_a_file_are(self):
        from omrpipe import lynotes
        got = lynotes.staves(self.ly)
        self.assertEqual((got["bars"], [s["id"] for s in got["staves"]], got["staves"][0]["voices"]),
                         (4, ["upper", "lower"], ["s", "a"]))
        up, low = got["staves"][0]["bars"], got["staves"][1]["bars"]
        self.assertEqual(up[0], ["0:C4/1"])                               # the pickup is a bar
        self.assertEqual(up[1], ["0:F4/2", "2:A4/1", "2:C5/1", "2:F4/1"])  # the shared f' once
        self.assertEqual(up[2][:3], ["0.333333:A4/0.333333", "0.666667:G4/0.333333", "0:E4/1"])
        self.assertEqual(up[3], ["0:C4/3", "0:F4/3"])                     # tied notes count
        self.assertEqual(low[1], ["0:F3/2", "2:F3/1"])                    # no grace note

    def test_the_truth_of_a_movement_comes_from_its_lilypond_file(self):
        path = os.path.join(self.tmp.name, "work.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"version": 1, "parts": [{"id": "solo"}, {"id": "upper", "voices": 2}, {"id": "lower"}],
                       "movements": [{"nr": 7, "ly": {"file": "song.ly", "staves": ["upper", "lower"]}}],
                       "sources": {}}, f)
        with contextlib.redirect_stdout(io.StringIO()):
            work.lytruth(work.load(path), 7)
        with open(os.path.join(self.tmp.name, "truth", "m07.json"), encoding="utf-8") as f:
            truth = json.load(f)
        self.assertEqual(sorted(truth["parts"]), ["lower", "upper"])
        self.assertEqual(truth["parts"]["lower"][2], {"bar": 3, "notes": ["0:C3/3"], "source": "ly"})

    def _song_work(self):
        path = os.path.join(self.tmp.name, "work.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"version": 1, "parts": [{"id": "upper", "voices": 2}, {"id": "lower"}],
                       "movements": [{"nr": 7, "ly": {"file": "song.ly"}}], "sources": {}}, f)
        loaded = work.load(path)
        with contextlib.redirect_stdout(io.StringIO()):
            work.lytruth(loaded, 7)
        return loaded, os.path.join(self.tmp.name, "truth", "m07.json")

    def _rewrite(self, old, new):
        with open(self.ly, encoding="utf-8") as f:
            text = f.read()
        self.assertIn(old, text)
        with open(self.ly, "w", encoding="utf-8") as f:
            f.write(text.replace(old, new, 1))

    def test_a_truth_older_than_its_lilypond_file_is_stale_and_not_scored_against(self):
        from omrpipe import truthcheck
        loaded, path = self._song_work()
        with open(path, encoding="utf-8") as f:
            self.assertEqual(json.load(f)["source_sha256"], {"song.ly": truthcheck.sha256_file(self.ly)})
        self.assertEqual(truthcheck.status(loaded, 7)["why"], "source hash")
        self._rewrite("\\version", "% a comment\n\\version")           # the file changes, not its notes
        self.assertEqual(truthcheck.status(loaded, 7)["status"], "ok")
        with open(path, encoding="utf-8") as f:
            old = json.load(f)
        old["parts"]["lower"][2]["notes"] = ["0:D3/3"]                  # as before a correction
        del old["source_sha256"]                                        # and from before the hash
        with open(path, "w", encoding="utf-8") as f:
            json.dump(old, f)
        got = truthcheck.status(loaded, 7)
        self.assertEqual((got["status"], got["differs"]), ("stale", ["lower 3"]))
        with self.assertRaises(SystemExit) as refused:
            truthcheck.require(loaded, 7, path)
        self.assertIn("lower 3", str(refused.exception))
        with contextlib.redirect_stdout(io.StringIO()) as said:
            self.assertEqual(truthcheck.main(loaded, ["all"]), 1)
        self.assertIn("m07: stale", said.getvalue())
        with contextlib.redirect_stdout(io.StringIO()):                 # made again: current
            work.lytruth(loaded, 7)
            self.assertEqual(truthcheck.main(loaded, ["all"]), 0)

    def test_a_truth_without_a_bar_settled_by_hand_is_stale(self):
        from omrpipe import truthcheck
        loaded, path = self._song_work()
        with open(os.path.join(self.tmp.name, "truth", "m07.settled.json"), "w", encoding="utf-8") as f:
            json.dump({"lower": {"3": {"notes": ["0:E3/3"], "why": "seen on the page"}}}, f)
        got = truthcheck.status(loaded, 7)
        self.assertEqual((got["status"], got["differs"]), ("stale", ["lower 3 (settled)"]))
        with open(os.path.join(self.tmp.name, "truth", "m07.settled.json"), "w", encoding="utf-8") as f:
            json.dump({"lower": {"3": {"notes": ["0:C3/3"]}}, "variants": {"x": {"lower": {"1": {"notes": []}}}}}, f)
        self.assertEqual(truthcheck.status(loaded, 7)["differs"], ["variants (settled)"])


class Turn(unittest.TestCase):
    """ingest --turn: a page that lies on its side is turned by what can be read on it."""

    def test_a_given_turn_is_made_and_recorded(self):
        from PIL import Image
        from omrpipe import ingest
        with tempfile.TemporaryDirectory() as tmp:
            src, dst = os.path.join(tmp, "a.png"), os.path.join(tmp, "b.png")
            Image.new("L", (40, 20), 255).save(src)
            self.assertEqual(ingest.main(src, dst, turn="90"), 0)
            with Image.open(dst) as im:
                self.assertEqual(im.size, (20, 40))
            with open(os.path.join(tmp, "b.turn.json"), encoding="utf-8") as f:
                self.assertEqual(json.load(f), {"asked": "90", "sure": True, "turn": 90})
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(ingest.main(src, dst, turn="45"), 2)

    @unittest.skipUnless(__import__("shutil").which("tesseract"), "needs tesseract")
    def test_a_page_on_its_side_is_turned_upright_and_a_blank_one_is_left(self):
        from PIL import Image, ImageDraw, ImageFont
        from omrpipe import ingest
        try:
            font = ImageFont.truetype("DejaVuSans.ttf", 40)
        except OSError:
            self.skipTest("needs the DejaVu Sans font")
        page = Image.new("L", (1200, 800), 255)
        draw = ImageDraw.Draw(page)
        for i, line in enumerate(("Praise the Lord with joyful hearts", "Sing a new song every morning",
                                  "Remain here with me and watch", "The kingdom of God is near")):
            draw.text((60, 80 + 150 * i), line, fill=0, font=font)
        found = ingest.find_turn(page.rotate(-90, expand=True))
        self.assertEqual((found["turn"], found["sure"]), (90, True))
        self.assertGreater(found["letters"]["90"], 2 * found["letters"]["270"])
        blank = ingest.find_turn(Image.new("L", (300, 200), 255))
        self.assertEqual((blank["turn"], blank["sure"]), (0, False))


if __name__ == "__main__":
    unittest.main()
