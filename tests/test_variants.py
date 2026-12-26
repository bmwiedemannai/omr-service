"""The variant stage: doubtful systems read again from transformed images (omrpipe/variants.py)."""
import json
import os
import sys
import tempfile
import unittest

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from omrpipe import risk, variants  # noqa: E402
from omrsvc.config import Config  # noqa: E402


def mnote(x, y, step="C", octave=5, dur="1", rest=False):
    return {"x": x, "y": y, "step": None if rest else step, "octave": None if rest else octave,
            "alter": 0, "dur": dur, "rest": rest, "chord": False, "voice": "1", "tie": False}


def read(path):
    with open(path, "rb") as f:
        return f.read()


def bar(bid, notes):
    return {"id": bid, "clef": "G2", "key": 0, "notes": notes}


class Geometry(unittest.TestCase):
    def test_the_map_is_cv2s_rotation_matrix_and_inverts(self):
        import cv2
        m, W, H = variants.affine(1000, 600, 1.15, 1.0)
        ref = cv2.getRotationMatrix2D((500.0, 300.0), 1.0, 1.15)
        ref[0, 2] += W / 2.0 - 500.0
        ref[1, 2] += H / 2.0 - 300.0
        self.assertTrue(np.allclose(np.array(m), ref))
        x, y = variants.apply(variants.invert(m), *variants.apply(m, 123.0, 456.0))
        self.assertAlmostEqual(x, 123.0)
        self.assertAlmostEqual(y, 456.0)

    def test_systems_from_the_layout_file_or_from_the_staff_rows(self):
        with tempfile.TemporaryDirectory() as d:
            lay = os.path.join(d, "p.layout.json")
            line = [[100, 200], [900, 200]]
            with open(lay, "w") as f:
                json.dump({"systems": [{"staffs": [{"lines": [line, [[100, 240], [900, 240]]], "space": 10}]}]}, f)
            self.assertEqual(variants.systems_of(lay, []), [(100, 200, 900, 240, 10.0)])
            bars = [bar("P1/s1/b1", [mnote(100, 300)]), bar("P1/s1/b2", [mnote(500, 300)]),
                    bar("P1/s1/b3", [mnote(120, 600)])]          # x jumps back: a new row
            self.assertEqual(len(variants.systems_of(os.path.join(d, "none.json"), bars)), 2)


class Compare(unittest.TestCase):
    def test_a_variant_bar_lands_on_the_reading_bar_by_position(self):
        bars = [bar("P1/s1/b1", [mnote(100, 100, "C"), mnote(150, 100, "D")]),
                bar("P1/s1/b2", [mnote(300, 100, "E")])]
        m, _w, _h = variants.affine(400, 200, 0.85, 0.0)
        key1 = variants.bar_key(bars[0]["notes"])
        # the variant read bar 1 alike and bar 2 as an F, positions on the variant image
        vb = [(key1, [variants.apply(m, 100, 100), variants.apply(m, 150, 100)]),
              (((0, 77, 1),), [variants.apply(m, 300, 100)])]
        vb = [(k, [variants.apply(variants.invert(m), *p) for p in pts]) for k, pts in vb]
        self.assertEqual(variants.compare_page(bars, vb, 10.0), {"P1/s1/b1": True, "P1/s1/b2": False})

    def test_far_notes_give_no_word(self):
        bars = [bar("P1/s1/b1", [mnote(100, 100)])]
        self.assertEqual(variants.compare_page(bars, [(("R",), [(400.0, 400.0)])], 10.0), {})


class Signs(unittest.TestCase):
    def test_variant_signs(self):
        self.assertEqual(risk.variant_features(None), {})
        self.assertEqual(risk.variant_features({"homr": [4, 1], "reader": [2, 0]}),
                         {"hvx.one": 1.0, "rvx.agrees": 1.0})
        self.assertEqual(risk.variant_features({"homr": [4, 3], "reader": [2, 1]}),
                         {"hvx.two": 1.0, "rvx.differs": 0.5, "rvx.agrees": 0.5})
        f = risk.features([], [], False, {"variants": {"homr": [4, 2], "reader": [0, 0]}})
        self.assertEqual(f, {"bar.empty": 1.0, "hvx.two": 1.0})

    def test_the_staffs_of_a_part_are_summed(self):
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, "variants.json"), "w") as f:
                json.dump({"bars": {"P1/s1/b3": {"homr": [4, 1], "reader": [2, 0]},
                                    "P1/s2/b3": {"homr": [4, 0], "reader": [2, 1]}}}, f)
            self.assertEqual(risk.load_variants(d), {(1, 3): {"homr": [8, 1], "reader": [4, 1], "fill_bad": 0}})
            self.assertEqual(risk.load_variants(os.path.join(d, "nothing")), {})


class Plan(unittest.TestCase):
    def job(self, d):
        import cv2
        os.makedirs(os.path.join(d, "page"))
        os.makedirs(os.path.join(d, "out"))
        img = np.full((400, 600), 255, np.uint8)
        for y0 in (50, 250):                       # two systems of one staff
            for k in range(5):
                img[y0 + 10 * k, 50:550] = 0
        cv2.imwrite(os.path.join(d, "page", "p001-t1.png"), img)
        lay = {"systems": [{"staffs": [{"lines": [[[50, y0 + 10 * k], [550, y0 + 10 * k]] for k in range(5)],
                                        "space": 10}]} for y0 in (50, 250)]}
        with open(os.path.join(d, "page", "p001-t1.layout.json"), "w") as f:
            json.dump(lay, f)
        with open(os.path.join(d, "job.json"), "w") as f:
            json.dump({"pages": [{"page": 1, "takes": [{"take": 1, "image": "page/p001-t1.png"}]}]}, f)
        man = {"version": 1, "pages": [{"image": "../page/p001-t1.png", "bars": [
            bar("P1/s1/b1", [mnote(100, 70)]), bar("P1/s1/b2", [mnote(100, 270)])]}]}
        with open(os.path.join(d, "out", "manifest.json"), "w") as f:
            json.dump(man, f)
        with open(os.path.join(d, "out", "review.json"), "w") as f:
            json.dump({"items": [{"kind": "bar", "page": 1, "take": 1, "part": "P1", "bar": 2, "risk": 0.05},
                                 {"kind": "bar", "page": 1, "take": 1, "part": "P1", "bar": 1, "risk": 0.001}]}, f)

    def test_only_the_doubtful_system_is_read_again_deterministically(self):
        import cv2
        with tempfile.TemporaryDirectory() as d:
            self.job(d)
            variants.plan(d, 0.02)
            pl = json.load(open(os.path.join(d, "var", "plan.json")))
            self.assertEqual([(p["kept"], p["systems"], p["bars"]) for p in pl["pages"]], [(1, 2, ["P1/s1/b2"])])
            self.assertEqual(variants.homr_items(d), sorted(f"var/h-{n}/p001-t1.png" for n, _s, _r in variants.HOMR))
            first = {p: read(os.path.join(d, p)) for p in variants.homr_items(d)}
            # the first system is painted white on the unscaled, rotated variant
            img = cv2.imread(os.path.join(d, "var", "h-rp10", "p001-t1.png"), cv2.IMREAD_GRAYSCALE)
            self.assertGreater(img[40:110, 100:500].min(), 200)
            self.assertLess(img[250:300, 100:500].min(), 100)
            rm = json.load(open(os.path.join(d, "var", "r-sc085", "manifest.json")))
            self.assertEqual([b["id"] for b in rm["pages"][0]["bars"]], ["P1/s1/b1", "P1/s1/b2"])
            self.assertEqual(rm["pages"][0]["bars"][1]["notes"][0]["x"],
                             round(variants.apply(variants.affine(600, 400, 0.85, 0)[0], 100, 270)[0]))
            variants.plan(d, 0.02)
            self.assertEqual(first, {p: read(os.path.join(d, p)) for p in variants.homr_items(d)})
            args = variants.reader_task_args(d, "4", "var/r-sc085/manifest.json")
            self.assertEqual(args[:4], ["--manifest", "var/r-sc085/manifest.json", "--out", "var/r-sc085/reader.json"])
            self.assertEqual(args[-1], "var/r-sc085/p001-t1.png")

    def test_compare_writes_the_counts_per_bar(self):
        with tempfile.TemporaryDirectory() as d:
            self.job(d)
            variants.plan(d, 0.02)
            with open(os.path.join(d, "var", "r-sc085", "reader.json"), "w") as f:
                json.dump({"bars": {"P1/s1/b2": {"agrees": False}, "P1/s1/b1": {"agrees": True}}}, f)
            variants.compare(d)
            v = json.load(open(os.path.join(d, "out", "variants.json")))
            self.assertEqual(v["bars"], {"P1/s1/b2": {"homr": [0, 0], "reader": [1, 1], "fill_bad": 0}})

    def test_a_variant_that_only_misses_the_metre_is_no_doubt_on_an_upbeat(self):
        """The vote of a variant leaves an upbeat open as "fill_bad" (the readers have the notes
        of the reading): counted apart, and taken off the differing words of an upbeat."""
        with tempfile.TemporaryDirectory() as d:
            self.job(d)
            variants.plan(d, 0.02)
            for name, why in (("r-sc085", "fill_bad"), ("r-rp10", "need_2_of:m9_differs")):
                os.makedirs(os.path.join(d, "var", name), exist_ok=True)
                with open(os.path.join(d, "var", name, "manifest.json"), "a"):
                    pass
                with open(os.path.join(d, "var", name, "reader.json"), "w") as f:
                    json.dump({"bars": {"P1/s1/b2": {"agrees": False, "why": why}}}, f)
            variants.compare(d)
            v = json.load(open(os.path.join(d, "out", "variants.json")))
            self.assertEqual(v["bars"], {"P1/s1/b2": {"homr": [0, 0], "reader": [2, 2], "fill_bad": 1}})
            word = risk.load_variants(os.path.join(d, "out"))[(1, 2)]
            self.assertEqual(risk.variant_features(word), {"rvx.differs": 1.0})
            self.assertEqual(risk.variant_features(risk.upbeat_variants(word)),
                             {"rvx.differs": 0.5, "rvx.agrees": 0.5})


    def test_homr_variants_have_no_word_on_a_line_without_its_own_clef(self):
        """A carried line (manifest "start"): the variant's system is read alone, on a guessed clef."""
        from unittest import mock
        with tempfile.TemporaryDirectory() as d:
            self.job(d)
            variants.plan(d, 0.02)
            seen = []
            with mock.patch.object(variants, "_variant_bars", return_value=[]), \
                    mock.patch.object(variants, "compare_page",
                                      side_effect=lambda bars, *a: seen.append([b["id"] for b in bars]) or {}):
                variants.compare(d)
                self.assertEqual(set(map(tuple, seen)), {("P1/s1/b2",)})
                path = os.path.join(d, "out", "manifest.json")
                man = json.load(open(path))
                man["pages"][0]["bars"][1]["start"] = {"state": "carried", "clef": "C4", "key": -1}
                json.dump(man, open(path, "w"))
                del seen[:]
                variants.compare(d)
                self.assertEqual(set(map(tuple, seen)), {()})


class FakeCfg:
    def __init__(self, engines=("omrpipe", "homr", "e11-reader"), model=""):
        self.engines = {e: None for e in engines}
        self.variant_risk_model, self.variant_pre, self.threads = model, 0.02, "4"


class Service(unittest.TestCase):
    def test_on_by_default(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "c.conf")
            with open(p, "w") as f:
                f.write("[server]\n[users]\nme = 0123456789abcdef0123\n")
            c = Config(p)
            self.assertTrue(c.variant_stage)
            self.assertEqual((c.variant_pre, c.variant_risk_model, c.variant_min_marked), (0.02, "", 5))
            with open(p, "w") as f:
                f.write("[server]\nvariant_stage = no\nvariant_risk_model = /x/m.json\n[users]\nme = 0123456789abcdef0123\n")
            c = Config(p)
            self.assertFalse(c.variant_stage)
            self.assertEqual(c.variant_risk_model, "/x/m.json")

    def test_the_packaged_model_knows_the_signs_and_the_shipped_one_the_fill_signs(self):
        stage, shipped = risk.load(variants.MODEL), risk.load()
        for k in ("hvx.one", "hvx.two", "rvx.agrees", "rvx.differs", "fill.long_short", "fill.fermata_short"):
            self.assertIn(k, stage["weights"])
        self.assertNotIn("hvx.one", shipped["weights"])
        self.assertIn("fill.long_short", shipped["weights"])

    def test_skipped_with_a_reason_where_an_engine_or_the_model_is_missing(self):
        self.assertIsNone(variants.skip_reason(FakeCfg()))
        self.assertEqual(variants.skip_reason(FakeCfg(("omrpipe", "homr"))), "no engine e11-reader configured")
        self.assertEqual(variants.skip_reason(FakeCfg(("omrpipe",))), "no engine homr or e11-reader configured")
        self.assertIn("not found", variants.skip_reason(FakeCfg(model="/nonexistent/m.json")))


class Stage(Plan):
    def run_with(self, d, fail=None):
        calls = []

        def stage(name, engine, args, items, creates):
            calls.append((name, engine, list(items)))
            if name == fail:
                return {items[0]: "rc 1"}
            if name == "variants":
                variants.plan(d, 0.02)
            elif name == "variants-compare":
                variants.compare(d)
            return {}
        return variants.run_stage(d, FakeCfg(), stage, ["--no-title", "--gpu", "no"]), calls

    def test_the_stage_runs_its_steps_and_moves_the_first_review_aside(self):
        with tempfile.TemporaryDirectory() as d:
            self.job(d)
            first = read(os.path.join(d, "out", "review.json"))
            res, calls = self.run_with(d)
            self.assertEqual(res, {"ran": True, "pre": 0.02, "pages": 1, "systems": 2, "kept": 1, "model": "variants"})
            self.assertEqual([c[0] for c in calls], ["variants", "variants-read", "variants-reader",
                                                     "variants-reader", "variants-compare"])
            self.assertEqual(calls[1][2], variants.homr_items(d))
            self.assertFalse(os.path.exists(os.path.join(d, "out", "review.json")))   # the runner reviews again
            self.assertEqual(read(os.path.join(d, "out", "review.first.json")), first)
            # the second review failed: the first one stands
            variants.restore_first(d)
            self.assertEqual(read(os.path.join(d, "out", "review.json")), first)
            self.assertFalse(os.path.exists(os.path.join(d, "out", "variants.json")))

    def test_a_failed_step_leaves_the_first_review(self):
        with tempfile.TemporaryDirectory() as d:
            self.job(d)
            first = read(os.path.join(d, "out", "review.json"))
            res, calls = self.run_with(d, fail="variants-read")
            self.assertEqual(res, {"ran": False, "reason": "homr failed (rc 1)"})
            self.assertEqual(calls[-1][0], "variants-read")
            self.assertEqual(read(os.path.join(d, "out", "review.json")), first)
            self.assertFalse(os.path.exists(os.path.join(d, "out", "variants.json")))

    def test_pages_with_fewer_marked_bars_than_min_marked_are_not_read_again(self):
        with tempfile.TemporaryDirectory() as d:
            self.job(d)            # bar 2 at risk 0.05: doubtful (>= pre) but not marked
            variants.plan(d, 0.02, min_marked=1)
            self.assertEqual(json.load(open(os.path.join(d, "var", "plan.json")))["pages"], [])
            with open(os.path.join(d, "out", "review.json"), "w") as f:
                json.dump({"items": [{"kind": "bar", "page": 1, "take": 1, "part": "P1", "bar": 2, "risk": 0.5},
                                     {"kind": "bar", "page": 1, "take": 1, "part": "P1", "bar": 1, "risk": 0.05}]}, f)
            variants.plan(d, 0.02, min_marked=1)
            pl = json.load(open(os.path.join(d, "var", "plan.json")))
            self.assertEqual((pl["min_marked"], pl["pages"][0]["kept"]), (1, 2))   # both bars >= pre
            variants.plan(d, 0.02, min_marked=2)
            self.assertEqual(json.load(open(os.path.join(d, "var", "plan.json")))["pages"], [])

    def test_no_qualifying_page_the_stage_does_nothing(self):
        with tempfile.TemporaryDirectory() as d:
            self.job(d)
            first = read(os.path.join(d, "out", "review.json"))
            calls = []

            def stage(name, engine, args, items, creates):
                calls.append((name, list(args)))
                if name == "variants":
                    variants.plan(d, 0.02, int(args[args.index("--min-marked") + 1]))
                return {}
            res = variants.run_stage(d, FakeCfg(), stage, ["--no-title"], min_marked=5)
            self.assertEqual(res, {"ran": False, "nothing_to_do": True,
                                   "reason": "no page with 5 or more marked bars"})
            self.assertEqual([c[0] for c in calls], ["variants"])
            self.assertEqual(read(os.path.join(d, "out", "review.json")), first)


if __name__ == "__main__":
    unittest.main()
