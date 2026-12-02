"""Unit tests for omrpipe ledger (every page accounted for) and draft (manifest drafts)."""
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from omrpipe import draft, ledger, work  # noqa: E402

MANIFEST = {
    "version": 1, "work": {"name": "w", "title": "W"},
    "parts": [{"id": "S", "name": "Soprano", "clef": "G2"}, {"id": "B", "name": "Basso", "clef": "F4"}],
    "movements": [{"nr": 1, "title": "one"}, {"nr": 2, "title": "two"},
                  {"nr": 3, "title": "three", "bars": 12, "not_read": "not placed: weak match"}],
    "sources": {"scan": {"files": ["a.png", "b.png", "c.png", "d.png", "e.png"], "kind": "scan",
                         "page_notes": {"5": "second take of photo 4"},
                         "movements": {"1": {"pages": [1, 3], "staves": ["S", "B"]},
                                       "2": {"pages": [4, 4]}}}}}


def write(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f)


def survey_page(image, systems_bars, staves=2):
    return {"image": image, "sp": 20, "staves": [{"y": 100 * i, "x0": 100, "x1": 2000, "clef": "G2",
                                                  "key": 0, "bars": systems_bars[0], "notes": 5}
                                                 for i in range(staves * len(systems_bars))],
            "systems": [list(range(k * staves, (k + 1) * staves)) for k in range(len(systems_bars))],
            "system_bars": systems_bars, "system_bars_spread": [[b - 1, b] for b in systems_bars]}


class Ledger(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        path = os.path.join(self.tmp.name, "work.json")
        write(path, MANIFEST)
        self.work = work.load(path)
        job = work.job_dir(self.work, "scan", 1)
        # page 1 read, page 2 crashed in homr, page 3 read with a marked bar
        write(os.path.join(job, "job.json"), {"pages": [{"page": 1}, {"page": 2}, {"page": 3}]})
        write(os.path.join(job, "out", "bars.json"), {
            "flags": [{"code": "engine.failed", "page": 2}],
            "bars": [{"part": p, "bar": b, "page": 1 if b <= 2 else 3, "shown": True}
                     for p in (1, 2) for b in (1, 2, 3)]})
        write(os.path.join(job, "out", "work-bars.json"), {
            "S": [{"bar": b, "risk": 0.5 if b == 3 else 0.0, "marks": [], "shown": True} for b in (1, 2, 3)],
            "B": [{"bar": b, "risk": 0.0, "marks": [], "shown": True} for b in (1, 2, 3)]})
        write(os.path.join(job, "out", "review.json"), {"items": []})
        self.job = job

    def test_every_page_has_a_status(self):
        led = ledger.ledger(self.work, "scan")
        status = {p["page"]: (p["status"], p.get("reason", "")) for p in led["pages"]}
        self.assertEqual(len(status), 5)
        self.assertEqual(status[1][0], "read")
        self.assertEqual(status[2][0], "not read")
        self.assertIn("engine.failed", status[2][1])
        self.assertEqual(status[3][0], "marked")
        self.assertIn("no staff map", status[4][1])            # movement 2 has no job
        self.assertEqual(status[5][1], "second take of photo 4")
        mv = {m["movement"]: m for m in led["movements"]}
        self.assertIsNone(mv[1]["bars_missing"])               # the crashed page is not counted
        self.assertFalse(led["complete"])
        self.assertEqual(mv[3]["bars_missing"], 12)            # a song not placed: its bars
        self.assertEqual(mv[3]["reason"], "not placed: weak match")

    def test_survey_counts_the_crashed_page(self):
        sv = os.path.join(self.tmp.name, "survey.json")
        write(sv, {"pages": [survey_page(os.path.join(self.job, "page", "p002-t1.png"), [4, 3]),   # split by the finder
                             survey_page(os.path.join(self.job, "page", "p001-t1.png"), [2]),
                             survey_page(os.path.join(work.job_dir(self.work, "scan", 2), "page",
                                                      "p001-t1.png"), [5])]})
        led = ledger.ledger(self.work, "scan", ledger.load_surveys([sv]))
        mv = {m["movement"]: m for m in led["movements"]}
        # the manifest says one system: the finder's two pieces are one system of 4 bars
        self.assertEqual(mv[1]["bars_missing"], 4)
        self.assertEqual(mv[1]["bars_missing_range"], [4, 4])
        self.assertEqual(mv[1]["missing_from"], "finder")
        self.assertEqual(mv[2]["bars_missing"], 5)             # no job: counted by the finder
        self.assertTrue(led["complete"])
        self.assertIn("too low", mv[1]["bars_after_too_low"])

    def test_deterministic(self):
        a = json.dumps(ledger.ledger(self.work, "scan"), sort_keys=True)
        b = json.dumps(ledger.ledger(self.work, "scan"), sort_keys=True)
        self.assertEqual(a, b)


class Draft(unittest.TestCase):
    def test_name_part(self):
        self.assertEqual(draft.name_part("Violino I")[0], "Vl1")
        self.assertEqual(draft.name_part("Violino II")[0], "Vl2")
        self.assertEqual(draft.name_part("Basso continuo")[0], "Bc")
        self.assertEqual(draft.name_part("Basso")[0], "B")
        self.assertEqual(draft.name_part("Soprano")[0], "S")
        self.assertIsNone(draft.name_part("xyz"))

    def test_match_system_from_the_bottom(self):
        idx, q = draft.match_system(["G2", "F4"], ["G2", "G2", "G2", "F4", "G2", "F4"])
        self.assertEqual(idx, [4, 5])
        self.assertEqual(q, 1.0)

    def test_segment_and_draft(self):
        def page(img, nsys, staves, indent_first=False, clefs=("G2", "F4"), key=1):
            sts = [{"y": 100 * i, "x0": 100, "x1": 2000, "clef": clefs[i % len(clefs)], "key": key,
                    "time": "3/4", "bars": 4, "notes": 9} for i in range(nsys * staves)]
            return {"image": img, "sp": 20, "staves": sts, "ink": 0.1,
                    "systems": [list(range(k * staves, (k + 1) * staves)) for k in range(nsys)],
                    "system_bars": [4] * nsys, "system_bars_spread": [[4, 4]] * nsys,
                    "system_info": [{"indent": indent_first and k == 0, "double_end": False}
                                    for k in range(nsys)], "title_ink": 0.0}
        empty = {"image": "t.png", "sp": 0, "staves": [], "systems": [], "empty": True, "ink": 0.01}
        pages = [empty, page("1.png", 2, 2), page("2.png", 2, 2),
                 page("3.png", 2, 2, indent_first=True, key=-1)]
        d = draft.draft({"pages": pages}, "scan", "/nonexistent.pdf", 300)
        src = d["sources"]["scan"]
        self.assertEqual(src["page_notes"], {"1": "no staffs found: title, text or empty page"})
        self.assertEqual([m["pages"] for _k, m in sorted(src["movements"].items())], [[2, 3], [4, 4]])
        self.assertEqual(d["movements"][0]["key"], 1)
        self.assertEqual(d["movements"][1]["key"], -1)
        self.assertEqual(d["movements"][0]["time"], "3/4")
        self.assertEqual([p["clef"] for p in d["parts"]], ["G2", "F4"])
        self.assertEqual(d, draft.draft({"pages": pages}, "scan", "/nonexistent.pdf", 300))


if __name__ == "__main__":
    unittest.main()
