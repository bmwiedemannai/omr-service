"""The risk model: features of a bar, the fit, the order it gives."""
import io
import json
import os
import sys
import tempfile
import unittest
from fractions import Fraction

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from omrpipe import musicxml, risk  # noqa: E402


def note(bar, dur, midi=60, voice="1", check=None, chord=False, whole=False):
    return musicxml.Note(0, 1, voice, bar, Fraction(0), midi, Fraction(dur), chord=chord,
                         whole_bar=whole, check=check)


def score(notes, bars, time="4/4"):
    return musicxml.Score(notes, [musicxml.Attr(0, 0, "time", 0, time)], [bars], [1], [[]], ["V"])


class Features(unittest.TestCase):
    def test_the_least_sure_note_of_the_bar_counts(self):
        f = risk.features([note(1, 2, check={"pp": "0.99", "pr": "0.9"}),
                           note(1, 2, check={"pp": "0.5", "pr": "0.95", "head": "shared", "off": "2"})],
                          [], False)
        self.assertEqual(f["homr.pp"], 0.6931)
        self.assertEqual(f["homr.pr"], 0.1054)
        self.assertEqual((f["homr.pp_n"], f["homr.head"], f["homr.off"]), (1.0, 1.0, 1.0))

    def test_a_unison_on_one_head_is_no_sign(self):
        """Two voices on one pitch are printed as one head: homr says head=unison."""
        f = risk.features([note(1, 2, check={"pp": "0.99", "pr": "0.99", "head": "unison", "off": "0"}),
                           note(1, 2, check={"pp": "0.99", "pr": "0.99", "head": "unison", "off": "0"})],
                          [], False)
        self.assertNotIn("homr.head", f)

    def test_the_checkers_flags_and_reasons_are_signs(self):
        f = risk.features([note(1, 4)], [{"checked": True, "flags": ["rhythm"],
                                          "review": [{"reason": "dot_amb"}]}], True)
        self.assertEqual(f, {"det.rhythm": 1.0, "det.why.dot_amb": 1.0, "bar.fill": 1.0})

    def test_a_bar_without_notes_is_empty_and_nothing_judges_it(self):
        self.assertEqual(risk.features([], [], False), {"bar.empty": 1.0})
        self.assertFalse(risk.informed([], []))
        self.assertTrue(risk.informed([note(1, 4, check={"pp": "1.0"})], []))
        self.assertTrue(risk.informed([note(1, 4)], [{"checked": True}]))
        self.assertFalse(risk.informed([note(1, 4)], [{"checked": False}]))


    def test_the_map_reader_agrees_differs_or_is_absent(self):
        n = [note(1, 4)]
        self.assertEqual(risk.features(n, [], False, {"reader": {"agrees": True, "fill_ok": True}}),
                         {"reader.agrees": 1.0})
        self.assertEqual(risk.features(n, [], False, {"reader": {"agrees": False, "fill_ok": False}}),
                         {"reader.differs": 1.0, "reader.fill_bad": 1.0})
        self.assertEqual(risk.features(n, [], False, {}), {})
        self.assertTrue(risk.informed(n, [], {"reader": {"agrees": True}}))


class Reader(unittest.TestCase):
    def test_every_staff_of_a_part_must_agree(self):
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, "reader.json"), "w") as f:
                json.dump({"version": 1, "bars": {
                    "P1/s1/b2": {"agrees": True, "fill_ok": True, "conf": 0.9, "reading": "0:60/4"},
                    "P1/s2/b2": {"agrees": False, "fill_ok": True, "conf": 0.7, "reading": "0:48/4"},
                    "P2/s1/b1": {"agrees": True, "fill_ok": False, "conf": 0.8, "reading": "R"}}}, f)
            got = risk.load_reader(d)
            self.assertEqual(got[(1, 2)], {"agrees": False, "fill_ok": True, "conf": 0.7,
                                           "reading": "0:60/4 | 0:48/4"})
            self.assertEqual(got[(2, 1)]["fill_ok"], False)
            self.assertEqual(risk.load_reader(os.path.join(d, "nothing")), {})

    def test_the_reader_task_names_the_jobs_key_models_and_the_files_to_upload(self):
        from omrpipe import reader
        with tempfile.TemporaryDirectory() as d:
            for sub in ("out", "page"):
                os.makedirs(os.path.join(d, sub))
            with open(os.path.join(d, "job.json"), "w") as f:
                json.dump({"key": -1, "detector": "synth/model/photo.pt"}, f)
            with open(os.path.join(d, "out", "manifest.json"), "w") as f:
                json.dump({"version": 1, "pages": [{"image": "../page/p001-t1.png", "bars": []}],
                           "empty": [{"image": "../page/p002-t1.png", "bars": []}]}, f)
            for name in ("p001-t1.png", "p001-t1.layout.json", "p002-t1.png"):
                open(os.path.join(d, "page", name), "w").close()
            self.assertEqual(reader.task_args(d, 4), [
                "--manifest", "out/manifest.json", "--out", "out/reader.json", "--threads", "4",
                "--det", "synth/model/photo.pt", "--key", "-1",
                "page/p001-t1.layout.json", "page/p001-t1.png", "page/p002-t1.png"])
            self.assertIn("--model", reader.task_args(d, 2, model="m.pt"))
            # the manifest's clefs, part by part, when the job has them
            with open(os.path.join(d, "job.json"), "w") as f:
                json.dump({"part_clefs": ["G2", None, "C1"]}, f)
            args = reader.task_args(d, 4)
            self.assertEqual(args[args.index("--part-clefs") + 1], "P1=G2,P3=C1")

    def test_a_confirmed_reading_gives_the_second_readers_word_to_the_risk_signs(self):
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, "reader.json"), "w") as f:
                json.dump({"version": 1, "bars": {
                    # M7 agrees, v4 differs: not agreed; the risk sign is v4's "differs"
                    "P1/s1/b1": {"agrees": False, "fill_ok": True, "conf": 0.9, "reading": "0:60/4",
                                 "confirm": False, "confirm_fill_ok": False, "why": "confirm_differs"},
                    # M7 differs, v4 agrees: not agreed; the risk sign is v4's "agrees"
                    "P1/s1/b2": {"agrees": False, "fill_ok": True, "conf": 0.5, "reading": "0:62/4",
                                 "confirm": True, "confirm_fill_ok": True},
                    # v4 has no reading of the bar: no risk sign
                    "P1/s1/b3": {"agrees": False, "fill_ok": True, "conf": 0.9, "reading": "0:64/4",
                                 "confirm": None, "why": "confirm_missing"},
                    # two staffs of a part: the risk word of both
                    "P2/s1/b1": {"agrees": True, "fill_ok": True, "conf": 0.9, "reading": "R",
                                 "confirm": True, "confirm_fill_ok": True},
                    "P2/s2/b1": {"agrees": True, "fill_ok": True, "conf": 0.9, "reading": "R",
                                 "confirm": True, "confirm_fill_ok": False}}}, f)
            got = risk.load_reader(d)
        n = [note(1, 4)]
        f = lambda k: risk.features(n, [], False, {"reader": got[k]})
        self.assertFalse(got[(1, 1)]["agrees"])                      # the confirmed word stays
        self.assertEqual(f((1, 1)), {"reader.differs": 1.0, "reader.fill_bad": 1.0})
        self.assertEqual(f((1, 2)), {"reader.agrees": 1.0})
        self.assertEqual(f((1, 3)), {})
        self.assertEqual(got[(2, 1)]["risk"], {"agrees": True, "fill_ok": False})
        # the base rate counts the second reader's word too
        agree = {"agrees": False, "fill_ok": True, "confirm": True, "confirm_fill_ok": True,
                 "risk": {"agrees": True, "fill_ok": True}}
        differ = {"agrees": False, "fill_ok": True, "risk": {"agrees": False, "fill_ok": True}}
        b = risk.reader_base([(0.0, differ)] * 10 + [(0.0, agree)] * 90)
        self.assertAlmostEqual(1 / (1 + 2.718281828 ** -b), 0.1, places=3)

    def test_base_rate_from_where_the_reader_disagrees(self):
        agree, differ = {"agrees": True, "fill_ok": True}, {"agrees": False, "fill_ok": True}
        scored = [(0.0, differ)] * 10 + [(0.0, agree)] * 90
        b = risk.reader_base(scored)
        self.assertAlmostEqual(1 / (1 + 2.718281828 ** -b), 0.1, places=3)
        # the reader's own bars do not fill the metre too often: no estimate
        bad = {"agrees": False, "fill_ok": False}
        self.assertIsNone(risk.reader_base([(0.0, bad)] * 11 + [(0.0, agree)] * 89))
        self.assertIsNone(risk.reader_base([(0.0, agree)] * 10))      # too few bars
        model = {"weights": {}, "default_base": -3.0, "sources": {"known": {"base": -2.0}}}
        self.assertEqual(risk.base(model, "known", -1.0)[0], -2.0)    # a fitted base wins
        self.assertEqual(risk.base(model, "new", -1.0)[0], -1.0)
        self.assertEqual(risk.base(model, "new")[0], -3.0)


class BarFill(unittest.TestCase):
    def test_a_voice_that_does_not_fill_the_metre(self):
        notes = [note(0, 1), note(1, 3), note(2, 4), note(3, 2), note(3, 2, chord=True),
                 note(4, 4, midi=None, whole=True), note(5, 1)]
        self.assertEqual(risk.bar_fill(score(notes, 6)), {(0, 1): True, (0, 3): True})

    def test_upbeat_and_last_bar_are_left_alone_and_other_metres_work(self):
        notes = [note(0, 1), note(1, 3), note(2, 2)]
        self.assertEqual(risk.bar_fill(score(notes, 3, "3/4")), {})


class Pieces(unittest.TestCase):
    """A score of several pieces (a songbook page): each has its own upbeat and last bar."""

    def test_every_piece_has_an_upbeat_and_a_last_bar(self):
        # two songs of three bars, each with an upbeat of a quarter and a last bar of three
        notes = [note(0, 1), note(1, 4), note(2, 3), note(3, 1), note(4, 4), note(5, 3)]
        sc = score(notes, 6)
        self.assertEqual(risk.edges(sc, [0, 3]), ({0, 3}, {2, 5}))
        self.assertEqual(risk.pickups(sc, [0, 3]), {(0, 0), (0, 2), (0, 3), (0, 5)})
        self.assertEqual(risk.bar_fill(sc, [0, 3]), {})
        # read as one piece the two bars in the middle are short
        self.assertEqual(risk.edges(sc), ({0}, {5}))
        self.assertEqual(risk.pickups(sc), {(0, 0), (0, 5)})
        self.assertEqual(risk.bar_fill(sc), {(0, 2): True, (0, 3): True})

    def test_a_short_last_bar_is_one_only_as_the_rest_of_the_upbeat(self):
        notes = [note(0, 1), note(1, 4), note(2, 2)]
        self.assertEqual(risk.pickups(score(notes, 3)), {(0, 0)})

    def test_a_full_first_bar_is_no_upbeat(self):
        notes = [note(0, 4), note(1, 4), note(2, 3)]
        self.assertEqual(risk.pickups(score(notes, 3)), set())

    def test_the_readers_word_on_an_upbeat(self):
        said = {"agrees": False, "why": "fill_bad", "fill_ok": False, "conf": 0.9,
                "risk": {"confirm": True, "fill_ok": False}}
        self.assertEqual(risk.upbeat_word(said), {"agrees": True, "fill_ok": True, "conf": 0.9,
                                                  "risk": {"confirm": True, "fill_ok": True}})
        other = {"agrees": False, "why": "ledger", "fill_ok": True}
        self.assertEqual(risk.upbeat_word(other), other)


def rows(source, n, base, lift, seed):
    """n bars: sign "a" lifts the share of wrong bars, sign "b" says nothing."""
    out, state = [], seed
    for i in range(n):
        state = (state * 1103515245 + 12345) % 2 ** 31
        a, b, u = i % 4 == 0, i % 3 == 0, state / 2 ** 31
        out.append({"source": source, "right": int(u >= (base * lift if a else base)), "notes": 1,
                    "features": {k: 1.0 for k, on in (("a", a), ("b", b)) if on}})
    return out


class Fit(unittest.TestCase):
    def setUp(self):
        self.rows = rows("easy", 3000, 0.02, 10, 1) + rows("hard", 3000, 0.08, 10, 2)

    def test_one_weight_per_sign_and_one_base_rate_per_source(self):
        model = risk.fit(self.rows)
        self.assertGreater(model["weights"]["a"], 2.0)
        self.assertLess(abs(model["weights"]["b"]), 0.5)
        self.assertLess(model["sources"]["easy"]["base"], model["sources"]["hard"]["base"])
        easy, hard = (risk.risk({"a": 1.0}, model, s) for s in ("easy", "hard"))
        self.assertLess(easy, hard)
        # an unknown source: the median base rate, said to be assumed
        self.assertTrue(easy < risk.risk({"a": 1.0}, model, "new") < hard)
        self.assertIn("assumed", risk.base(model, "new")[1])
        self.assertIn("fitted", risk.base(model, "easy")[1])

    def test_the_fit_gives_the_same_bytes_and_the_weights_carry_over(self):
        self.assertEqual(json.dumps(risk.fit(self.rows), sort_keys=True),
                         json.dumps(risk.fit(list(self.rows)), sort_keys=True))
        out = io.StringIO()
        result = risk.test(self.rows, out=out)
        # fitted on the other source only, the sign still finds the wrong bars
        self.assertGreater(result["hard"]["auc"], 0.7)
        self.assertGreater(result["easy"]["caught"][2], 0.5)

    def test_a_model_file_is_read_once_and_a_missing_one_is_no_model(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertIsNone(risk.load(os.path.join(tmp, "none.json")))
            path = os.path.join(tmp, "m.json")
            with open(path, "w") as f:
                json.dump(risk.fit(self.rows), f)
            self.assertEqual(sorted(risk.load(path)["weights"]), ["a", "b"])


class Shipped(unittest.TestCase):
    def test_the_shipped_model_knows_its_sources_and_orders_plain_cases(self):
        model = risk.load()
        self.assertIsNotNone(model)
        self.assertGreaterEqual(len(model["sources"]), 5)
        calm = risk.risk({"homr.pp": 0.01, "homr.pr": 0.1}, model)
        self.assertLess(calm, risk.MARK_RISK)
        # a missing accidental raises the risk; with the map reader disagreeing it is marked
        self.assertGreater(risk.risk({"det.missing_acc": 1.0}, model), calm)
        self.assertGreater(risk.risk({"det.missing_acc": 1.0, "reader.differs": 1.0}, model),
                           risk.MARK_RISK)
        # the reader agreeing lowers it
        self.assertLess(risk.risk({"det.missing_acc": 1.0, "reader.agrees": 1.0}, model),
                        risk.risk({"det.missing_acc": 1.0}, model))


if __name__ == "__main__":
    unittest.main()
