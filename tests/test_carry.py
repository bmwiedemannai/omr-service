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

    def test_an_unsure_line_gets_no_mark(self):
        self.assertEqual(carry.marks([page(1, [printed()], [unsure()])])[0][1], [None])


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
        pages = [page(1, [printed("G2", -2)]), page(2, [none("carried")])]
        self.assertEqual(carry.plan(pages)[0]["reread"], [])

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
