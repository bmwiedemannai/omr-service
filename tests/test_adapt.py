"""Unit tests for omrpipe adapt: gold bars, the guard, the hard-print statement."""
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from omrpipe import adapt  # noqa: E402

WORK = {"parts": [{"id": "S", "clef": "G2"}, {"id": "Org", "clef": "G2", "voices": 3},
                  {"id": "X", "clef": "N"}],
        "movements": [{"nr": 1, "time": "4/4"}]}


def bar(n, notes, marks=(), shown=True):
    return {"bar": n, "notes": list(notes), "marks": list(marks), "shown": shown}


class GoldTest(unittest.TestCase):
    def test_rules(self):
        full = ["0:C5/2", "2:D5/2"]
        wb = {"S": [bar(1, full), bar(2, full, ["e11.missed_note"]), bar(3, full, ["e11.unsure"]),
                    bar(4, ["0:C5/2"]), bar(5, full, ["attr.clef_differs"]), bar(6, full),
                    bar(7, full), bar(8, full, shown=False), bar(9, []), bar(10, full)],
              "Org": [bar(1, full)], "X": [bar(1, full)]}
        reader = {(1, 1): {"agrees": True, "fill_ok": True}, (1, 2): {"agrees": True},
                  (1, 3): {"agrees": True, "fill_ok": True}, (1, 4): {"agrees": True},
                  (1, 5): {"agrees": True}, (1, 6): {"agrees": False, "fill_ok": True},
                  (1, 7): {"agrees": True, "fill_ok": False}, (2, 1): {"agrees": True}}
        gold, why, metre = adapt.gold_bars(WORK, 1, wb, reader)
        self.assertEqual(gold, {"S": [1, 3]})
        self.assertEqual(metre, {"bar_quarters": "4", "from": "manifest"})
        self.assertEqual(why, {"bars_with_notes": 8, "gold": 2, "checker_flag": 1,
                               "does_not_fill": 1, "clef_differs": 1, "reader_differs": 1,
                               "reader_fill_bad": 1, "no_reader_word": 1})

    def test_metre_from_bars(self):
        wb = {"S": [bar(1, ["0:C5/3"]), bar(2, ["0:C5/3"]), bar(3, ["0:C5/4"])]}
        gold, why, metre = adapt.gold_bars({"parts": WORK["parts"][:1], "movements": []}, 1, wb,
                                           {(1, k): {"agrees": True} for k in (1, 2, 3)})
        self.assertEqual(metre["bar_quarters"], "3")
        self.assertEqual(gold, {"S": [1, 2]})


class HardPrintTest(unittest.TestCase):
    def test_statement(self):
        h = adapt.hard_print(73, 100)
        self.assertTrue(h["hard_print"])
        self.assertTrue(h["sure"])
        self.assertEqual(h["sentence"], "hard print: 73 % of bars marked")
        e = adapt.hard_print(10, 100)
        self.assertFalse(e["hard_print"])
        self.assertTrue(e["sure"])
        self.assertNotIn("sentence", e)
        small = adapt.hard_print(16, 40)                # above the threshold, 40 bars only
        self.assertTrue(small["hard_print"])
        self.assertFalse(small["sure"])
        self.assertIsNone(adapt.hard_print(5, 5)["hard_print"])     # too few bars to say
        self.assertIsNone(adapt.hard_print(0, 0)["hard_print"])

    def test_reenter_rule(self):
        self.assertEqual(adapt.REENTER, 0.60)
        r = adapt.hard_print(3916, 5751)                # the Requiem, 68 %
        self.assertTrue(r["reenter"]["sure"])
        self.assertEqual(r["reenter"]["advice"], "re-enter by hand or seek another scan")
        self.assertEqual(r["sentence"], "hard print: 68 % of bars marked")
        self.assertNotIn("reenter", adapt.hard_print(24, 100))      # Taize-like: review it
        self.assertNotIn("reenter", adapt.hard_print(55, 100))
        near = adapt.hard_print(62, 100)                # interval 52-71 %: said, not sure
        self.assertFalse(near["reenter"]["sure"])
        self.assertIn("not sure", near["reenter"]["advice"])
        self.assertNotIn("reenter", adapt.hard_print(20, 20))       # too few bars


class GuardTest(unittest.TestCase):
    def test_merge_counts_and_marks_changed_bars(self):
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "out"))
            full = ["0:C5/2", "2:D5/2"]
            with open(os.path.join(d, "out", "work-bars.json"), "w") as f:
                json.dump({"S": [bar(1, full), bar(2, full, ["e11.missed_note"]), bar(3, full),
                                 bar(4, full)]}, f)

            def entry(ok):
                return {"agrees": ok, "fill_ok": True, "conf": 0.9, "reading": "x"}
            base = {"model_sha256": "a", "bars": {"P1/s1/b1": entry(False), "P1/s1/b2": entry(False),
                                                   "P1/s1/b3": entry(False), "P1/s1/b4": entry(True)}}
            new = {"model_sha256": "b", "bars": {"P1/s1/b1": entry(True), "P1/s1/b2": entry(True),
                                                  "P1/s1/b3": entry(False), "P1/s1/b4": entry(False)}}
            for name, obj in (("base.json", base), ("new.json", new)):
                with open(os.path.join(d, name), "w") as f:
                    json.dump(obj, f)
            c, newly = adapt.merge(d, {"parts": [{"id": "S", "clef": "G2"}]},
                                   os.path.join(d, "base.json"), os.path.join(d, "new.json"))
            self.assertEqual(newly, ["P1/s1/b1", "P1/s1/b2"])
            self.assertEqual((c["differs_before_flagged"], c["newly_agreed_flagged"]), (1, 1))
            self.assertEqual((c["differs_before_unflagged"], c["newly_agreed_unflagged"]), (2, 1))
            self.assertEqual(c["newly_differs"], 1)
            with open(os.path.join(d, "out", "reader.json")) as f:
                out = json.load(f)
            self.assertTrue(out["bars"]["P1/s1/b1"]["agrees"])
            self.assertFalse(out["bars"]["P1/s1/b1"]["before"]["agrees"])
            self.assertNotIn("before", out["bars"]["P1/s1/b3"])
            self.assertEqual(out["adapted"]["base_model_sha256"], "a")

    def test_guard(self):
        # Ricordi, 1 Dec 2026: flagged 22 of 118 turned, unflagged 14 of 38: accepted
        self.assertTrue(adapt.guard({"newly_agreed_flagged": 22, "differs_before_flagged": 118,
                                     "newly_agreed_unflagged": 14,
                                     "differs_before_unflagged": 38})["accepted"])
        # a reader that turns most flagged disagreements and few others: rejected
        self.assertFalse(adapt.guard({"newly_agreed_flagged": 60, "differs_before_flagged": 100,
                                      "newly_agreed_unflagged": 5,
                                      "differs_before_unflagged": 50})["accepted"])
        self.assertTrue(adapt.guard({})["accepted"])


if __name__ == "__main__":
    unittest.main()
