"""Clef and key carried across systems and pages (omrpipe/carry.py)."""
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from omrpipe import carry  # noqa: E402


def printed(clef="G2", key=-2, **more):
    return {"state": "printed", "read": {"clef": clef, "clef_p": 0.999, "key": key, "key_p": 0.999},
            "clef": clef, "key": key, "clefs_inside": [], "keys_inside": [], **more}


def none(state="none", key=0, **more):
    return {"state": state, "read": {"clef": "none", "clef_p": 0.995, "key": key, "key_p": 1.0},
            "clef": "G2", "key": None, "clefs_inside": [], "keys_inside": [], **more}


def unsure():
    return {"state": "unsure", "read": {"clef": "none", "clef_p": 0.7, "key": 0, "key_p": 1.0},
            "clef": "G2", "key": None, "clefs_inside": [], "keys_inside": []}


def page(number, *systems, grand=()):
    """systems: lists of starts, one per staff; None: a page without staffs."""
    lines = None
    if systems and systems[0] is not None:
        lines = [[dict(s, grand=j in grand, unit=j) for j, s in enumerate(row)] for row in systems]
    return {"page": number, "take": 1, "image": f"page/p{number:03d}.png",
            "layout": f"page/p{number:03d}.layout.json", "lines": lines}


class Rule(unittest.TestCase):
    def test_a_line_without_clef_continues_the_system_above(self):
        pages = [page(1, [printed("G2", -2), printed("F4", -2)], [none(), none()])]
        marks = carry.marks(pages)
        self.assertEqual(marks[0][0], [None, None])
        self.assertEqual(marks[0][1][1], {"state": "carried", "clef": "F4", "key": -2, "conf": 0.995,
                                          "systems_back": 1,
                                          "from": {"page": 1, "image": "page/p001.png", "system": 0, "staff": 1}})

    def test_across_page_breaks_and_pages_without_clefs(self):
        pages = [page(1, [printed("C4", -1)]), page(2, [none()], [none()]), page(3, [none()])]
        mark = carry.marks(pages)[2][0][0]
        self.assertEqual((mark["state"], mark["clef"], mark["key"], mark["systems_back"]), ("carried", "C4", -1, 3))
        self.assertEqual(mark["from"]["page"], 1)

    def test_the_states_homr_gives_such_lines_do_not_matter(self):
        pages = [page(1, [printed("C3", 1)], [none("continued")]), page(2, [none("carried")])]
        self.assertEqual(carry.marks(pages)[1][0][0]["clef"], "C3")

    def test_a_key_printed_without_clef_wins(self):
        pages = [page(1, [printed("G2", -2)], [none(key=1)], [none()])]
        marks = carry.marks(pages)[0]
        self.assertEqual((marks[1][0]["key"], marks[2][0]["key"]), (1, 1))

    def test_what_stops_the_way_back(self):
        cases = [
            ([page(1, [printed(), printed()]), page(2, [none()])], "another number of staffs on the way back"),
            ([page(1, [printed()]), page(2, None), page(3, [none()])], "a page without staffs lies in between"),
            ([page(1, [printed(clefs_inside=["C4"])]), page(2, [none()])],
             "the reading claims a clef change inside a system on the way back"),
            ([page(1, [printed(keys_inside=[0])]), page(2, [none()])],
             "the reading claims a key change inside a system on the way back"),
            ([page(1, [printed()], [unsure()]), page(2, [none()])],
             "a system whose clef reading is not sure lies in between"),
            ([page(1, [none()])], "the job begins without a clef on this staff"),
            ([page(1, [printed("C2")]), page(2, [none()])], "the clef C2 is not one the readers write"),
            ([page(1, [dict(printed("G2", 0, key_against_system=True), key=-1)]), page(2, [none()])],
             "the key at the system that prints the clef is not sure"),
        ]
        for pages, why in cases:
            self.assertEqual(carry.marks(pages)[-1][0][0], {"state": "none", "why": why})

    def test_a_key_against_its_system_holds_where_the_reading_starts_with_it(self):
        pages = [page(1, [printed("G2", 0, key_against_system=True)]), page(2, [none()])]
        self.assertEqual(carry.marks(pages)[1][0][0]["key"], 0)

    def test_a_key_change_further_back_than_a_printed_key_does_not_stop(self):
        pages = [page(1, [printed("G2", -2, keys_inside=[1])], [none(key=1)], [none()])]
        self.assertEqual(carry.marks(pages)[0][2][0]["key"], 1)

    def test_a_grand_staff_is_left_alone(self):
        pages = [page(1, [printed(), printed()], grand=(0, 1)), page(2, [none(), none()], grand=(0, 1))]
        self.assertEqual(carry.marks(pages)[1][0][0], {"state": "none", "why": "a grand staff"})

    def test_a_line_that_starts_far_right_continues_nothing(self):
        # homr found the second staff of page 1 and the first of page 2 only from x = 900 on
        def layout(*systems):
            return carry._lines({"systems": [{"staffs": [
                {"unit": j, "grand": False, "space": 10.0, "start": start,
                 "lines": [[[x, 10 * k], [2000, 10 * k]] for k in range(5)]}
                for j, (x, start) in enumerate(row)]} for row in systems]})

        def marks(*pages):
            return carry.marks([dict(page(n), lines=lines) for n, lines in enumerate(pages, 1)])
        here = {"state": "none", "why": "the line starts far right of the page's staff edge"}
        behind = {"state": "none",
                  "why": "a line that starts far right of the page's staff edge lies in between"}
        first = [(100, printed("F4", -1)), (100, printed("C3", -1))]
        both = [(100, none()), (100, none())]
        # within the page: the line itself, and what would continue the staff through it;
        # the staff beside it is carried as before
        one = marks(layout(first, [(100, none()), (900, none("continued"))], both))[0]
        self.assertEqual([one[1][1], one[2][1]], [here, behind])
        self.assertEqual([one[1][0]["clef"], one[2][0]["clef"]], ["F4", "F4"])
        # a key signature of its own does not help: the clef is not known
        self.assertEqual(marks(layout(first, [(100, none()), (900, none(key=2))]))[0][1][1], here)
        # across the page break, on both sides of it
        two = marks(layout(first), layout([(100, none()), (900, none("carried"))], both), layout(both))
        self.assertEqual([two[1][0][1], two[1][1][1], two[2][0][1]], [here, behind, behind])
        self.assertEqual(two[2][0][0]["from"]["page"], 1)
        # up to 8 staff spaces are an indent; a far line that prints its clef stands and is a source
        self.assertEqual(marks(layout(first, [(100, none()), (180, none())]))[0][1][1]["state"], "carried")
        coda = marks(layout(first, [(100, none()), (900, printed("G2", 2))], both))[0]
        self.assertIsNone(coda[1][1])
        self.assertEqual((coda[2][1]["clef"], coda[2][1]["key"]), ("G2", 2))

    def test_a_far_line_gets_no_carry_in(self):
        lines = [[dict(none(), grand=False, unit=0, far=False), dict(none(), grand=False, unit=1, far=True)]]
        out, files = carry.plan([page(1, [printed("F4", 0), printed("C3", 0)]), dict(page(2), lines=lines)])
        units = files["page/p002.carry.json"]["units"]
        self.assertEqual((units[0]["clef"], units[1]), ("F4", None))
        self.assertEqual(out["counts"]["none_why"], {"the line starts far right of the page's staff edge": 1})

    def test_an_unsure_line_whose_reading_starts_with_another_clef_is_in_doubt(self):
        mark = carry.marks([page(1, [printed()], [unsure()])])[0][1][0]
        self.assertEqual(mark, {"state": "doubt", "why": "the clef model and the reading differ at the line's start",
                                "read": "none", "conf": 0.7, "clef": "G2"})

    def test_an_unsure_line_the_reading_agrees_with_gets_no_mark(self):
        line = dict(printed("C3"), state="unsure", read={"clef": "C3", "clef_p": 0.73, "key": -2, "key_p": 0.999})
        self.assertEqual(carry.marks([page(1, [line])])[0][0], [None])

    def test_a_withheld_clef_is_no_doubt_where_the_reading_starts_with_the_second_models_clef(self):
        # homr --clef-key-second: the first model reads C3, the second F4, the transformer wrote F4
        read = {"clef": "C3", "clef_p": 0.999, "key": -3, "key_p": 0.999,
                "second": {"clef": "F4", "clef_p": 0.998, "key": -3, "key_p": 0.999}}
        line = dict(printed("C3", -3), state="unsure", against_second=True, read=read, clef="F4")
        self.assertEqual(carry.marks([page(1, [line])])[0][0], [None])
        # the second model is not sure of its clef: in doubt as before
        low = dict(line, read=dict(read, second=dict(read["second"], clef_p=0.97)))
        self.assertEqual(carry.marks([page(1, [low])])[0][0][0],
                         {"state": "doubt", "why": "the clef model and the reading differ at the line's start",
                          "read": "C3", "conf": 0.999, "clef": "F4"})
        # the transformer wrote neither model's clef: in doubt as before
        other = dict(line, clef="G2")
        self.assertEqual(carry.marks([page(1, [other])])[0][0][0]["state"], "doubt")
        # without the flag the second reading decides nothing
        plain = {k: v for k, v in line.items() if k != "against_second"}
        self.assertEqual(carry.marks([page(1, [plain])])[0][0][0]["state"], "doubt")
        # the check for a repeated clef inside the line stays
        twice = dict(line, clefs_inside=["F4"])
        self.assertEqual(carry.marks([page(1, [twice])])[0][0][0]["why"],
                         "a clef inside the line repeats the one in effect")
        # and nothing is carried from the line
        self.assertEqual(carry.marks([page(1, [line], [none()])])[0][1][0],
                         {"state": "none", "why": "a system whose clef reading is not sure lies in between"})

    def test_a_sure_clef_the_reading_does_not_start_with_is_in_doubt(self):
        line = dict(printed("C4"), clef="F4")
        self.assertEqual(carry.marks([page(1, [line])])[0][0][0]["state"], "doubt")
        # and nothing is carried from such a line
        self.assertEqual(carry.marks([page(1, [line], [none()])])[0][1][0],
                         {"state": "none",
                          "why": "the reading of the system that prints the clef does not stand on that clef"})

    def test_a_second_clef_that_repeats_the_one_in_effect_is_in_doubt(self):
        mark = carry.marks([page(1, [printed("F4", clefs_inside=["F4"])])])[0][0][0]
        self.assertEqual(mark, {"state": "doubt", "why": "a clef inside the line repeats the one in effect",
                                "clef": "F4"})
        self.assertEqual(carry.marks([page(1, [printed("F4", clefs_inside=["C4", "F4"])])])[0][0], [None])
        self.assertEqual(carry.marks([page(1, [printed("F4", clefs_inside=["C4", "C4"])])])[0][0][0]["state"],
                         "doubt")

    def test_given_clefs_and_grand_staffs_are_never_in_doubt(self):
        given = dict(printed("G2"), state="given", read={"clef": "none", "clef_p": 1.0, "key": 0, "key_p": 1.0})
        self.assertEqual(carry.marks([page(1, [given])])[0][0], [None])
        halves = [dict(printed("F4"), clef="G2"), dict(printed("F4"), clef="G2")]
        self.assertEqual(carry.marks([page(1, halves, grand=(0, 1))])[0][0], [None, None])


class Plan(unittest.TestCase):
    def test_the_carry_in_of_a_page_names_what_crosses_the_break(self):
        pages = [page(1, [printed("G2", -2), printed("F4", -2)]),
                 page(2, [none(), printed("F4", -2)], [none(), none()])]
        out, files = carry.plan(pages)
        self.assertEqual(list(files), ["page/p002.carry.json"])
        units = files["page/p002.carry.json"]["units"]
        self.assertEqual((units[0]["clef"], units[0]["key"], units[1]), ("G2", -2, None))
        self.assertEqual(out["reread"], [2])
        self.assertEqual(out["counts"]["carried"], 3)
        self.assertEqual(out["counts"]["carried_across_pages"], 2)

    def test_a_page_read_with_its_carry_in_is_not_read_again(self):
        pages = [page(1, [printed("G2", -2)]), page(2, [dict(none("carried"), key=-2)])]
        out = carry.plan(pages)[0]
        self.assertEqual((out["reread"], out["reread_images"]), ([], []))

    def test_a_page_read_with_another_carry_in_is_read_again(self):
        """The page before got a new take with another key: the old carried reading is stale."""
        pages = [page(1, [printed("G2", -2)]), page(2, [dict(none("carried"), key=1)])]
        out = carry.plan(pages)[0]
        self.assertEqual((out["reread"], out["reread_images"]), ([2], ["page/p002.png"]))

    def test_every_take_of_a_page_has_its_marks_and_its_carry_in(self):
        """assemble takes the take the reader doubts least: a second take must not come without marks."""
        second = dict(page(2, [none()], [none()]), take=2, image="page/p002-t2.png", layout="page/p002-t2.layout.json")
        pages = [page(1, [printed("C4", -1)]), dict(page(2, [dict(none("carried"), key=-1, clef="C4")]), others=[second])]
        out, files = carry.plan(pages)
        self.assertEqual([(p["page"], p["take"]) for p in out["pages"]], [(1, 1), (2, 1), (2, 2)])
        self.assertEqual([[m["state"] for row in out["pages"][2]["systems"] for m in row]], [["carried", "carried"]])
        self.assertEqual(sorted(files), ["page/p002-t2.carry.json", "page/p002.carry.json"])
        self.assertEqual(files["page/p002-t2.carry.json"]["units"][0]["clef"], "C4")
        # the first take is read with its carry-in already, the second not yet
        self.assertEqual((out["reread"], out["reread_images"]), ([2], ["page/p002-t2.png"]))
        self.assertEqual(out["counts"]["lines"], 2)          # the lines of the print, counted once

    def test_a_page_stands_in_the_chain_with_its_first_take_that_has_line_starts(self):
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "page"))
            staff = lambda start: {"systems": [{"staffs": [{"grand": False, "unit": 0, **start}]}]}
            for name, lay in (("p001-t1", staff({})), ("p001-t2", staff({"start": printed("C4", -1)})),
                              ("p002-t1", staff({"start": none()}))):
                with open(os.path.join(d, "page", name + ".layout.json"), "w") as f:
                    json.dump(lay, f)
            take = lambda p, t: {"take": t, "image": f"page/p{p:03d}-t{t}.png", "layout": f"page/p{p:03d}-t{t}.layout.json"}
            with open(os.path.join(d, "job.json"), "w") as f:
                json.dump({"pages": [{"page": 1, "takes": [take(1, 1), take(1, 2)]},
                                     {"page": 2, "takes": [take(2, 1)]}]}, f)
            pages = carry.job_pages(d)
            self.assertEqual([(p["page"], p["take"], bool(p["lines"]), len(p["others"])) for p in pages],
                             [(1, 2, True, 0), (2, 1, True, 0)])
            out = carry.run(d)
            self.assertEqual((out["counts"]["carried_across_pages"], out["reread_images"]), (1, ["page/p002-t1.png"]))

    def test_a_print_with_all_clefs_has_nothing_to_carry(self):
        out, files = carry.plan([page(1, [printed()], [printed()]), page(2, [printed()])])
        self.assertEqual((files, out["reread"], out["counts"]["carried"], out["counts"]["none"]), ({}, [], 0, 0))

    def test_layouts_without_line_starts(self):
        self.assertIsNone(carry._lines({"systems": [{"staffs": [{"unit": 0, "grand": False}]}]}))
        self.assertIsNone(carry._lines(None))

    def test_the_job_files(self):
        with tempfile.TemporaryDirectory() as job:
            os.makedirs(os.path.join(job, "page"))
            takes = []
            for n, start in ((1, printed("C4", -1)), (2, none())):
                layout = {"version": 1, "sections": [], "systems": [
                    {"barlines": [], "staffs": [{"unit": 0, "grand": False, "space": 10, "lines": [], "start": start}]}]}
                with open(os.path.join(job, f"page/p{n}.layout.json"), "w") as f:
                    json.dump(layout, f)
                takes.append({"page": n, "takes": [{"take": 1, "image": f"page/p{n}.png",
                                                    "layout": f"page/p{n}.layout.json"}]})
            with open(os.path.join(job, "job.json"), "w") as f:
                json.dump({"pages": takes}, f)
            self.assertEqual(carry.main(job), 0)
            with open(os.path.join(job, "page/p2.carry.json")) as f:
                self.assertEqual(json.load(f)["units"][0]["clef"], "C4")
            marks = carry.load(job)
            self.assertEqual(marks[(2, 1)][0][0]["state"], "carried")
            self.assertEqual(marks[(1, 1)], [[None]])


if __name__ == "__main__":
    unittest.main()


# ---- the service with [server] carry = yes: stand-in homr, two pages, the second without clef
import textwrap  # noqa: E402

try:
    import test_service as TS  # noqa: E402
except ImportError:                                     # pragma: no cover
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import test_service as TS  # noqa: E402

ONE_STAFF = """<?xml version="1.0"?><score-partwise version="4.0"><part-list>
<score-part id="P1"><part-name>Voice</part-name></score-part></part-list><part id="P1">
<measure number="1"><attributes><divisions>1</divisions><key><fifths>%d</fifths></key>
<time><beats>4</beats><beat-type>4</beat-type></time>
<clef><sign>%s</sign><line>%d</line></clef></attributes>
<note><pitch><step>%s</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type><!-- imgpos: 100, 50 --></note>
</measure></part></score-partwise>
"""
FAKE_HOMR_LINES = """
import json, os, sys
page = sys.argv[-1]
stem = os.path.splitext(page)[0]
first = os.path.basename(stem).startswith("p001")
given = sys.argv[sys.argv.index("--carry-in") + 1] if "--carry-in" in sys.argv else None
with open(os.environ["FAKE_CALLS"], "a") as f:
    f.write(page + (" carry-in " + given if given else "") + ("" if "--line-starts" in sys.argv else " NO-LINE-STARTS") + "\\n")
if os.environ.get("FAKE_FAIL_SECOND") and given:
    sys.exit("No staffs found")
if first:
    state, clef, key, read = "printed", ("C", 4), -1, {"clef": "C4", "clef_p": 0.999, "key": -1, "key_p": 0.999}
else:
    read = {"clef": "none", "clef_p": 0.995, "key": 0, "key_p": 1.0}
    state, clef, key = ("none", ("G", 2), 0)
    if given:
        unit = json.load(open(given))["units"][0]
        state, clef, key = "carried", (unit["clef"][0], int(unit["clef"][1])), unit["key"]
# the same notehead, read with the clef in effect: A3 under the tenor clef, B4 under the guessed G clef
with open(stem + ".musicxml", "w") as f:
    f.write(open(os.environ["FAKE_READING"]).read() % (key, clef[0], clef[1], "A" if clef[0] == "C" else "B"))
lines = [[[50, 30 + 10 * k], [300, 30 + 10 * k]] for k in range(5)]
start = {"state": state, "read": read, "clef": "%s%d" % clef, "key": key, "clefs_inside": [], "keys_inside": []}
staff = {"unit": 0, "grand": False, "space": 10.0, "lines": lines, "start": start}
if os.environ.get("FAKE_NO_STARTS"):         # a homr without the clef/key model
    del staff["start"]
with open(stem + ".layout.json", "w") as f:
    json.dump({"version": 1, "sections": [{"file": os.path.basename(stem) + ".musicxml", "systems": [0]}],
               "systems": [{"barlines": [], "staffs": [staff]}]}, f)
"""


@unittest.skipIf(TS.Image is None, "needs PIL for the ingest stage")
class InTheService(unittest.TestCase):
    def service(self, carry_on=True):
        svc = TS.Service("run_job")
        svc.setUp()
        self.addCleanup(svc.doCleanups)
        svc.stop()
        t = svc.tmp.name
        with open(os.path.join(t, "homr.py"), "w") as f:
            f.write(textwrap.dedent(FAKE_HOMR_LINES))
        with open(os.path.join(t, "reading.musicxml"), "w") as f:
            f.write(ONE_STAFF)
        if carry_on:
            text = _text(svc.conf).replace("[server]", "[server]\ncarry = yes", 1)
            with open(svc.conf, "w") as f:
                f.write(text)
        svc.start()
        return svc

    def job_dir(self, svc, job):
        return svc.srv.store.path(job["id"])

    def test_the_second_page_is_read_again_with_the_clef_of_the_first(self):
        svc = self.service()
        job = svc.run_job({(1, 1): TS.png(), (2, 1): TS.png()})
        self.assertEqual((job["state"], job["error"]), ("done", ""))
        d = self.job_dir(svc, job)
        calls = _text(svc.calls).split("\n")
        self.assertIn("page/p002-t1.png carry-in page/p002-t1.carry.json", calls)
        self.assertEqual(sum(c.startswith("page/p002-t1.png") for c in calls), 2)
        self.assertEqual(sum(c.startswith("page/p001-t1.png") for c in calls), 1)
        self.assertFalse(any("NO-LINE-STARTS" in c for c in calls))
        with open(os.path.join(d, "page/p002-t1.carry.json")) as f:
            unit = json.load(f)["units"][0]
        self.assertEqual((unit["clef"], unit["key"], unit["from"]["page"]), ("C4", -1, 1))
        with open(os.path.join(d, "out/carry.json")) as f:
            out = json.load(f)
        self.assertEqual(out["reread"], [])
        self.assertEqual(out["pages"][1]["systems"][0][0]["state"], "carried")
        with open(os.path.join(d, "out/manifest.json")) as f:
            bars = [b for p in json.load(f)["pages"] for b in p["bars"]]
        self.assertEqual([(b["clef"], b["key"], b["notes"][0]["step"], "start" in b) for b in bars],
                         [("C4", -1, "A", False), ("C4", -1, "A", True)])
        self.assertEqual(bars[1]["start"]["from"], {"page": 1, "image": "page/p001-t1.png", "system": 0, "staff": 0})
        self.assertFalse(glob_first(d))
        with open(os.path.join(d, "job.json")) as f:
            self.assertEqual(json.load(f)["carry"], {"ran": True, "lines": 2, "carried": 1, "carried_across_pages": 1,
                                                     "none": 0, "doubt": 0, "read_with_carry_in": [2]})

    def test_a_failed_second_reading_keeps_the_first(self):
        os.environ["FAKE_FAIL_SECOND"] = "1"
        self.addCleanup(os.environ.pop, "FAKE_FAIL_SECOND", None)
        svc = self.service()
        job = svc.run_job({(1, 1): TS.png(), (2, 1): TS.png()})
        self.assertEqual(job["state"], "done")
        d = self.job_dir(svc, job)
        with open(os.path.join(d, "out/manifest.json")) as f:
            bars = [b for p in json.load(f)["pages"] for b in p["bars"]]
        # the first reading (guessed G clef) with the mark of the carried clef: the readers will differ
        self.assertEqual((bars[1]["clef"], bars[1]["start"]["clef"]), ("G2", "C4"))
        with open(os.path.join(d, "job.json")) as f:
            spec = json.load(f)
        self.assertTrue(any("second time" in p["detail"] for p in spec["problems"]))
        self.assertEqual(spec["carry"]["read_with_carry_in"], [])
        self.assertFalse(glob_first(d))

    def test_a_homr_that_writes_no_line_starts_is_named(self):
        """carry = yes with a homr that lacks the clef/key model: nothing happens, and job.json says why."""
        os.environ["FAKE_NO_STARTS"] = "1"
        self.addCleanup(os.environ.pop, "FAKE_NO_STARTS", None)
        svc = self.service()
        job = svc.run_job({(1, 1): TS.png(), (2, 1): TS.png()})
        self.assertEqual((job["state"], job["error"]), ("done", ""))
        d = self.job_dir(svc, job)
        self.assertFalse(os.path.exists(os.path.join(d, "out/carry.json")))
        with open(os.path.join(d, "job.json")) as f:
            note = json.load(f)["carry"]
        self.assertFalse(note["ran"])
        self.assertIn("--clef-key-model", note["reason"])

    def test_without_the_option_nothing_is_carried(self):
        svc = self.service(carry_on=False)
        job = svc.run_job({(1, 1): TS.png(), (2, 1): TS.png()})
        d = self.job_dir(svc, job)
        calls = [c for c in _text(svc.calls).split("\n") if c]
        self.assertEqual(len(calls), 2)
        self.assertTrue(all(c.endswith("NO-LINE-STARTS") for c in calls))
        self.assertFalse(os.path.exists(os.path.join(d, "out/carry.json")))
        with open(os.path.join(d, "out/manifest.json")) as f:
            self.assertFalse(any("start" in b for p in json.load(f)["pages"] for b in p["bars"]))


def _text(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def glob_first(job_dir):
    return [n for n in os.listdir(os.path.join(job_dir, "page")) if n.endswith(".first")]
