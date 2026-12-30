"""Unit tests for the assemble and review stages."""
import json
import os
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from fractions import Fraction as F

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from omrpipe import assemble, musicxml, review  # noqa: E402


def note(step, octave, dur, voice, staff, rest=False, pos=None):
    pitch = "<rest/>" if rest else f"<pitch><step>{step}</step><octave>{octave}</octave></pitch>"
    comment = f"<!-- imgpos: {pos[0]}, {pos[1]} -->" if pos else ""
    return (f"<note>{pitch}<duration>{dur}</duration><voice>{voice}</voice><type>quarter</type>"
            f"<staff>{staff}</staff>{comment}</note>")


def back(n):
    return f"<backup><duration>{n}</duration></backup>"


def page(measures, divisions=2, key=-2):
    head = (f"<attributes><divisions>{divisions}</divisions><key><fifths>{key}</fifths></key>"
            "<time><beats>2</beats><beat-type>4</beat-type></time><staves>2</staves>"
            '<part-symbol>brace</part-symbol><clef number="1"><sign>G</sign><line>2</line></clef>'
            '<clef number="2"><sign>F</sign><line>4</line></clef></attributes>')
    body = "".join(f'<measure number="{i + 1}">{head if i == 0 else ""}{m}</measure>'
                   for i, m in enumerate(measures))
    return ('<?xml version="1.0"?><score-partwise version="4.0"><identification><encoding>'
            "<software>homr</software></encoding></identification><part-list>"
            '<score-part id="P1"><part-name>Piano</part-name></score-part></part-list>'
            f'<part id="P1">{body}</part></score-partwise>')


# bar 1: both voices on both staves. bar 2, upper staff: beat 1 only voice 1 has a note
# (one notehead, two stems), beat 2 a shared rest; lower staff: only voice 5 at all.
D = 2


def bar1(d):
    return (note("A", 4, d, 1, 1, pos=(10, 10)) + note("B", 4, d, 1, 1) + back(2 * d)
            + note("F", 4, d, 2, 1, pos=(10, 30)) + note("G", 4, d, 2, 1) + back(2 * d)
            + note("C", 4, d, 5, 2, pos=(10, 90)) + note("D", 4, d, 5, 2) + back(2 * d)
            + note("F", 3, 2 * d, 6, 2, pos=(12, 110)))


BAR1 = bar1(D)
BAR2 = (note("C", 5, D, 1, 1) + note("C", 5, D, 1, 1, rest=True) + back(2 * D)
        + note("E", 4, D, 5, 2) + note("E", 4, D, 5, 2))


class Assemble(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        os.makedirs(os.path.join(self.tmp.name, "page"))

    def job(self, pages, **options):
        spec = {"title": "T", "layout": "choir", "part_names": [], "pages": []}
        spec.update(options)
        for i, text in enumerate(pages, 1):
            rel = f"page/p{i:03d}-t1.musicxml"
            if text is not None:
                with open(os.path.join(self.tmp.name, rel), "w", encoding="utf-8") as f:
                    f.write(text)
            spec["pages"].append({"page": i, "takes": [{"take": 1, "image": rel[:-9] + ".png",
                                                        "reading": rel, "sha256": "ab" * 32}]})
        with open(os.path.join(self.tmp.name, "job.json"), "w", encoding="utf-8") as f:
            json.dump(spec, f)
        assemble.main(self.tmp.name)
        out = os.path.join(self.tmp.name, "out")
        with open(os.path.join(out, "bars.json"), encoding="utf-8") as f:
            return musicxml.read(os.path.join(out, "score.musicxml")), json.load(f)

    def test_choir_layout_gives_one_part_per_staff_with_complete_voices(self):
        score, bars = self.job([page([BAR1, BAR2])], part_names=["Frauen", "Männer"])
        self.assertEqual((score.bars, score.staves, score.names), ([2, 2], [1, 1], ["Frauen", "Männer"]))
        clefs = [(a.part, a.value) for a in score.attrs if a.kind == "clef"]
        self.assertEqual(clefs, [(0, "G2"), (1, "F4")])
        got = lambda part, bar: sorted((n.voice, n.onset, n.midi) for n in score.notes
                                       if (n.part, n.bar) == (part, bar))
        # bar 1 is untouched: the half note in the lower voice covers both beats
        self.assertEqual(got(1, 0), [("1", F(0), 60), ("1", F(1), 62), ("2", F(0), 53)])
        # bar 2: the note voice 1 had alone is in both voices, the rest is not copied
        self.assertEqual(got(0, 1), [("1", F(0), 72), ("1", F(1), None), ("2", F(0), 72)])
        self.assertEqual(got(1, 1), [("1", F(0), 64), ("1", F(1), 64), ("2", F(0), 64), ("2", F(1), 64)])
        self.assertEqual([(r["part"], r["bar"], r["shared"]) for r in bars["bars"]],
                         [(1, 1, 0), (1, 2, 1), (2, 1, 0), (2, 2, 2)])
        self.assertEqual(bars["bars"][0]["bbox"], [10, 10, 10, 30])
        self.assertEqual(bars["flags"], [])

    def test_a_name_for_every_voice_of_a_choir_score_names_the_staffs_in_pairs(self):
        score, _ = self.job([page([BAR1, BAR2])], part_names=["S", "A", "T", "B"])
        self.assertEqual(score.names, ["S / A", "T / B"])
        score, _ = self.job([page([BAR1, BAR2])], part_names=["S", "A", "T"])
        self.assertEqual(score.names, ["S", "A"])

    def test_as_is_layout_keeps_the_part(self):
        score, _ = self.job([page([BAR1, BAR2])], layout="asis")
        self.assertEqual((score.bars, score.staves, score.names), ([2], [2], ["Piano"]))
        self.assertEqual(len([n for n in score.notes if n.midi is not None]), 10)

    def test_pages_are_joined_with_one_divisions_value_and_no_repeated_attributes(self):
        second = page([bar1(3)], divisions=3)       # the same music counted in thirds
        score, bars = self.job([page([BAR1, BAR2]), second])
        self.assertEqual(score.bars, [3, 3])
        self.assertEqual(bars["divisions"], 6)
        self.assertEqual(sorted((a.bar, a.kind) for a in score.attrs if a.part == 0),
                         [(0, "clef"), (0, "key"), (0, "time")])
        third = [(n.onset, n.midi, n.dur) for n in score.notes if (n.part, n.bar, n.voice) == (0, 2, "1")]
        self.assertEqual(third, [(F(0), 69, F(1)), (F(1), 71, F(1))])
        self.assertEqual(sorted({r["page"] for r in bars["bars"] if r["bar"] == 3}), [2])

    def test_a_key_change_on_a_later_page_is_kept(self):
        score, _ = self.job([page([BAR1]), page([BAR1], key=1)])
        self.assertEqual([(a.bar, a.value) for a in score.attrs if a.part == 0 and a.kind == "key"],
                         [(0, "-2"), (1, "1")])

    def clefs_after_a_change_in_the_bar(self, next_page):
        """Upper staff: G2, an F4 inside bar 1, then next_page. The clefs as (bar, sign)."""
        change = '<attributes><clef number="1"><sign>F</sign><line>4</line></clef></attributes>'
        inside = note("A", 4, D, 1, 1) + change + note("C", 3, D, 1, 1) + back(2 * D) + note("F", 3, 2 * D, 6, 2)
        self.job([page([inside]), next_page], layout="asis")
        part = ET.parse(os.path.join(self.tmp.name, "out", "score.musicxml")).getroot().find("part")
        return [(n, c.findtext("sign")) for n, m in enumerate(part.findall("measure"), 1)
                for c in m.iter("clef") if c.get("number") == "1"]

    def test_a_clef_that_goes_back_after_a_change_inside_a_bar_is_kept(self):
        self.assertEqual(self.clefs_after_a_change_in_the_bar(page([BAR1])), [(1, "G"), (1, "F"), (2, "G")])

    def test_a_clef_that_repeats_a_change_inside_a_bar_is_dropped(self):
        same = page([BAR1]).replace("<sign>G</sign><line>2</line>", "<sign>F</sign><line>4</line>")
        self.assertEqual(self.clefs_after_a_change_in_the_bar(same), [(1, "G"), (1, "F")])

    def test_a_page_without_a_reading_is_flagged_and_the_rest_assembled(self):
        score, bars = self.job([page([BAR1]), None])
        self.assertEqual(score.bars, [1, 1])
        self.assertEqual([(f["code"], f["page"]) for f in bars["flags"]], [("engine.failed", 2)])

    def test_a_clef_other_than_the_manifest_gives_the_part_marks_its_bars(self):
        # choir layout: the upper staff (G2) is told "C1", the lower (F4) is told right
        self.job([page([BAR1, BAR2])], part_names=["S", "B"], part_clefs=["C1", "F4"])
        review.review(self.tmp.name)
        with open(os.path.join(self.tmp.name, "out", "review.json"), encoding="utf-8") as f:
            items = [i for i in json.load(f)["items"] if i["kind"] == "bar"]
        marked = {(i["part"], i["bar"]): i["risk"] for i in items
                  if any(r["code"] == "attr.clef_differs" for r in i["reasons"])}
        self.assertEqual(sorted(marked), [("P1", 1), ("P1", 2)])
        self.assertTrue(all(r >= review.CLEF_RISK for r in marked.values()))
        detail = next(r["detail"] for i in items for r in i["reasons"] if r["code"] == "attr.clef_differs")
        self.assertIn("G2", detail)
        self.assertIn("C1", detail)

    def test_a_bar_of_rests_goes_to_the_manifest_apart_for_the_map_reader(self):
        rests = (note("C", 5, 2 * D, 1, 1, rest=True, pos=(40, 12)) + back(2 * D)
                 + note("E", 3, D, 5, 2, pos=(40, 95)) + note("E", 3, D, 5, 2))
        self.job([page([BAR1, rests])], layout="asis")
        with open(os.path.join(self.tmp.name, "out", "manifest.json"), encoding="utf-8") as f:
            man = json.load(f)
        ids = [b["id"] for p in man["pages"] for b in p["bars"]]
        # the checker's list: every staff-bar with a note; the upper staff of bar 2 is rests only
        self.assertEqual(ids, ["P1/s1/b1", "P1/s2/b1", "P1/s2/b2"])
        self.assertEqual([(p["image"], [b["id"] for b in p["bars"]]) for p in man["empty"]],
                         [("../page/p001-t1.png", ["P1/s1/b2"])])
        self.assertEqual(man["empty"][0]["bars"][0]["notes"][0]["x"], 40)

    def test_the_manifest_has_every_notes_onset_as_the_reading_has_it(self):
        # upper staff: voice 1 has two quarters, voice 2 enters on the second quarter only
        late = (note("A", 4, D, 1, 1, pos=(40, 12)) + note("B", 4, D, 1, 1, pos=(60, 10))
                + back(D) + note("F", 4, D, 2, 1, pos=(60, 20)) + back(2 * D)
                + note("E", 3, 2 * D, 5, 2, pos=(40, 95)))
        self.job([page([BAR1, late])], layout="asis")
        with open(os.path.join(self.tmp.name, "out", "manifest.json"), encoding="utf-8") as f:
            man = json.load(f)
        bars = {b["id"]: b["notes"] for p in man["pages"] for b in p["bars"]}
        self.assertEqual([(n["step"], n["voice"], n["onset"], n["dur"]) for n in bars["P1/s1/b2"]],
                         [("A", "1", "0", "1"), ("B", "1", "1", "1"), ("F", "2", "1", "1")])
        self.assertEqual([n["onset"] for n in bars["P1/s2/b2"]], ["0"])
        self.assertTrue(all("onset" in n for notes in bars.values() for n in notes))

    def test_a_bar_of_rests_where_the_map_reader_reads_notes_is_marked(self):
        rests = (note("C", 5, 2 * D, 1, 1, rest=True, pos=(40, 12)) + back(2 * D)
                 + note("E", 3, 2 * D, 5, 2, rest=True, pos=(40, 95)))
        self.job([page([BAR1, rests])], layout="asis")
        with open(os.path.join(self.tmp.name, "out", "reader.json"), "w", encoding="utf-8") as f:
            json.dump({"version": 1, "pages": [], "bars": {
                "P1/s1/b2": {"agrees": False, "fill_ok": True, "conf": 0.9, "reading": "0:72/2"}}}, f)
        review.review(self.tmp.name)
        with open(os.path.join(self.tmp.name, "out", "review.json"), encoding="utf-8") as f:
            item = next(i for i in json.load(f)["items"] if i["kind"] == "bar" and i["bar"] == 2)
        self.assertIn("reader.notes_in_empty", [r["code"] for r in item["reasons"]])
        self.assertGreaterEqual(item["risk"], review.DISAGREE)

    def test_staffs_only_the_map_reader_sees_are_page_items(self):
        self.job([page([BAR1, BAR2])])
        with open(os.path.join(self.tmp.name, "out", "reader.json"), "w", encoding="utf-8") as f:
            json.dump({"version": 1, "bars": {}, "pages": [
                {"image": "../page/p001-t1.png", "missing": [[0, 200, 900, 260]],
                 "extra": [[0, 400, 900, 460]]}]}, f)
        review.review(self.tmp.name)
        with open(os.path.join(self.tmp.name, "out", "review.json"), encoding="utf-8") as f:
            items = [i for i in json.load(f)["items"] if i["kind"] == "page"]
        got = sorted((i["reasons"][0]["code"], i["page"], i["take"], i["bbox"], i["risk"]) for i in items)
        self.assertEqual(got, [("layout.staff_extra", 1, 1, [0, 400, 900, 460], review.STAFF_EXTRA),
                               ("layout.staff_missing", 1, 1, [0, 200, 900, 260], review.STAFF_MISSING)])

    def test_a_tenor_clef_told_with_its_octave_is_no_clef_difference(self):
        self.job([page([BAR1, BAR2])], part_names=["T", "B"], part_clefs=["G2-8", None])
        review.review(self.tmp.name)
        with open(os.path.join(self.tmp.name, "out", "review.json"), encoding="utf-8") as f:
            codes = {r["code"] for i in json.load(f)["items"] for r in i["reasons"]}
        self.assertNotIn("attr.clef_differs", codes)

    def test_review_lists_every_bar_and_normalises_the_pdf_id(self):
        self.job([page([BAR1, BAR2])])
        pdf = os.path.join(self.tmp.name, "out", "score.pdf")
        ids = []
        for path_dependent in ("1C58720F2863AD8364D1321942122872", "72F36FA9995509E76120C22F2B7D9D3C"):
            with open(pdf, "wb") as f:
                f.write(b"%PDF-1.4\nbody\ntrailer << /ID [<" + path_dependent.encode() + b"><"
                        + path_dependent.encode() + b">] >>\n%%EOF\n")
            review.review(self.tmp.name)
            with open(pdf, "rb") as f:
                ids.append(f.read())
        self.assertEqual(ids[0], ids[1])
        self.assertNotIn(b"72F36FA9995509E7", ids[1])
        with open(os.path.join(self.tmp.name, "out", "review.json"), encoding="utf-8") as f:
            r = json.load(f)
        self.assertEqual(r["summary"]["unverified"], 4)
        self.assertEqual([i["id"] for i in r["items"]], ["r0001", "r0002", "r0003", "r0004"])
        self.assertEqual(r["items"][1]["reasons"][1]["code"], "asm.shared_notehead")


class Takes(Assemble):
    def two_takes(self, first, second):
        spec = {"title": "", "layout": "asis", "part_names": [], "pages": [{"page": 1, "takes": []}]}
        for n, text in ((1, first), (2, second)):
            rel = f"page/p001-t{n}.musicxml"
            with open(os.path.join(self.tmp.name, rel), "w", encoding="utf-8") as f:
                f.write(text)
            spec["pages"][0]["takes"].append({"take": n, "image": rel[:-9] + ".png", "reading": rel,
                                              "sha256": "ef" * 32})
        with open(os.path.join(self.tmp.name, "job.json"), "w", encoding="utf-8") as f:
            json.dump(spec, f)
        assemble.main(self.tmp.name)
        review.review(self.tmp.name)
        out = os.path.join(self.tmp.name, "out")
        with open(os.path.join(out, "bars.json"), encoding="utf-8") as f:
            bars = json.load(f)
        with open(os.path.join(out, "review.json"), encoding="utf-8") as f:
            return musicxml.read(os.path.join(out, "score.musicxml")), bars, json.load(f)

    def test_the_take_the_reader_doubts_less_wins_a_bar_and_the_bar_is_listed(self):
        sure = "<!-- check: pr=0.99 pp=0.99 head=own off=0 -->"
        # a source whose bars are often wrong (bench photos): homr's doubt alone marks a bar
        # there; with the default base (risk model of 1 Dec 2026) it would need the reader
        unsure = "<!-- check: pr=0.99 pp=0.40 head=shared off=2 -->"
        q = lambda step, check: note(step, 4, 2, 1, 1, pos=(10, 10)).replace("</note>", check + "</note>")
        first = parts(single([q("G", sure) + q("A", sure), q("B", unsure) + q("C", sure)]))
        second = parts(single([q("G", sure) + q("A", sure), q("D", sure) + q("C", sure)]))
        score, bars, rev = self.two_takes(first, second)
        # take 2 has no doubts, so it carries the page; bar 2 differs between the takes
        self.assertEqual([n.midi for n in score.notes], [67, 69, 62, 60])
        self.assertEqual([(r["bar"], r["take"], "takes" in r) for r in bars["bars"]],
                         [(1, 2, False), (2, 2, True)])
        top = rev["items"][0]
        self.assertEqual((top["bar"], top["reasons"][0]["code"]), (2, "vote.takes_disagree"))
        self.assertIn("take 1: 0:B4/1 1:C4/1; take 2: 0:D4/1 1:C4/1", top["reasons"][0]["detail"])

    def test_with_two_takes_the_carrier_keeps_its_bar_and_three_takes_decide_by_majority(self):
        sure = "<!-- check: pr=0.99 pp=0.99 head=own off=0 -->"
        unsure = "<!-- check: pr=0.99 pp=0.40 head=shared off=2 -->"
        q = lambda step, check: note(step, 4, 2, 1, 1, pos=(10, 10)).replace("</note>", check + "</note>")
        first = parts(single([q("G", sure) + q("A", sure), q("B", unsure) + q("C", sure),
                              q("E", sure) + q("F", sure)]))
        second = parts(single([q("G", unsure) + q("A", unsure), q("D", sure) + q("C", sure),
                               q("E", unsure) + q("F", sure)]))
        score, bars, rev = self.two_takes(first, second)
        self.assertEqual([n.midi for n in score.notes], [67, 69, 71, 60, 64, 65])   # all from take 1
        self.assertEqual([(r["bar"], r["take"]) for r in bars["bars"]], [(1, 1), (2, 1), (3, 1)])
        self.assertEqual(rev["items"][0]["reasons"][-2]["code"], "vote.takes_disagree")
        # a third take that reads bar 2 like take 2: two against one
        third = second.replace("pp=0.40", "pp=0.41")
        rel = "page/p001-t3.musicxml"
        with open(os.path.join(self.tmp.name, rel), "w", encoding="utf-8") as f:
            f.write(third)
        with open(os.path.join(self.tmp.name, "job.json"), encoding="utf-8") as f:
            spec = json.load(f)
        spec["pages"][0]["takes"].append({"take": 3, "image": "page/p001-t3.png", "reading": rel})
        with open(os.path.join(self.tmp.name, "job.json"), "w", encoding="utf-8") as f:
            json.dump(spec, f)
        assemble.main(self.tmp.name)
        score = musicxml.read(os.path.join(self.tmp.name, "out", "score.musicxml"))
        self.assertEqual([n.midi for n in score.notes], [67, 69, 62, 60, 64, 65])   # bar 2 by majority

    def test_a_bar_written_out_by_hand_replaces_the_reading_and_leaves_the_list(self):
        unsure = "<!-- check: pr=0.99 pp=0.40 head=shared off=2 -->"
        q = lambda step, x: note(step, 4, 2, 1, 1, pos=(x, 50)).replace("</note>", unsure + "</note>")
        text = parts(single([q("G", 10) + q("A", 60), q("B", 110) + q("C", 160)]))
        spec = {"title": "", "layout": "asis", "part_names": [], "fixes": {"P1:2": "D4+F#4/1/2 E4/1/2 r/1 | G3/2~"},
                "pages": [{"page": 1, "takes": [{"take": 1, "image": "page/p001-t1.png",
                                                 "reading": "page/p001-t1.musicxml"}]}]}
        with open(os.path.join(self.tmp.name, "page/p001-t1.musicxml"), "w", encoding="utf-8") as f:
            f.write(text)

        def run():
            with open(os.path.join(self.tmp.name, "job.json"), "w", encoding="utf-8") as f:
                json.dump(spec, f)
            assemble.main(self.tmp.name)
            review.review(self.tmp.name)
            out = os.path.join(self.tmp.name, "out")
            with open(os.path.join(out, "review.json"), encoding="utf-8") as f:
                rev = json.load(f)
            with open(os.path.join(out, "bars.json"), encoding="utf-8") as f:
                return musicxml.read(os.path.join(out, "score.musicxml")), json.load(f), rev
        score, bars, rev = run()
        second = [(n.voice, n.onset, n.midi, n.dur, n.chord, n.tie_start) for n in score.notes if n.bar == 1]
        self.assertEqual(second, [("1", F(0), 62, F(1, 2), False, False), ("1", F(0), 66, F(1, 2), True, False),
                                  ("1", F(1, 2), 64, F(1, 2), False, False), ("1", F(1), None, F(1), False, False),
                                  ("2", F(0), 55, F(2), False, True)])
        # the new notes sit where the old ones were, so a crop and lyrics still find the bar
        self.assertEqual([n.pos for n in score.notes if n.bar == 1 and n.midi], [(110, 50), (110, 50), (135, 50), (110, 50)])
        self.assertEqual([i["bar"] for i in rev["items"]], [1])           # bar 2 needs no look any more
        self.assertEqual(rev["summary"]["fixed_by_hand"], 1)
        # the line names every pitch in full: F4 where the key has F sharp is F natural, and
        # the list asks whether that is meant
        spec["fixes"] = {"P1:2": "D4+F4/1/2 E4/1/2 r/1 | G3/2~"}
        score, bars, rev = run()
        self.assertEqual([n.midi for n in score.notes if n.bar == 1][:2], [62, 65])
        asked = [i for i in rev["items"] if i["reasons"][0]["code"] == "fix.natural_in_key"]
        self.assertEqual([(i["bar"], i["part"], i["risk"]) for i in asked], [(2, "P1", 0.3)])
        self.assertIn("F4 without a sign", asked[0]["reasons"][0]["detail"])
        self.assertIn("write F#4", asked[0]["reasons"][0]["detail"])
        # a correction that cannot be read changes nothing and says so
        spec["fixes"] = {"P1:2": "D4/1 X9/1", "P3:1": "C4/1"}
        score, bars, rev = run()
        self.assertEqual([n.midi for n in score.notes if n.bar == 1], [71, 60])
        self.assertEqual([f["code"] for f in bars["flags"]], ["asm.fix_not_applied", "asm.fix_not_applied"])

    def test_only_a_barline_the_reader_was_not_sure_of_is_listed(self):
        """A double barline or a repeat sign the reader was sure of is what a page has."""
        q = lambda step, x: note(step, 4, 4, 1, 1, pos=(x, 50))
        line = lambda pr: f'<barline location="right"><bar-style>light-light</bar-style><!-- check: pr={pr} --></barline>'
        for pr, listed in (("0.48", [(["attr.barline_unsure"], 0.3, 1)]), ("0.63", [])):
            text = parts(single([q("G", 10) + line(pr), q("A", 60), q("B", 110)]))
            with open(os.path.join(self.tmp.name, "page/p001-t1.musicxml"), "w", encoding="utf-8") as f:
                f.write(text)
            with open(os.path.join(self.tmp.name, "job.json"), "w", encoding="utf-8") as f:
                json.dump({"title": "", "layout": "asis", "part_names": [], "pages": [{"page": 1, "takes": [
                    {"take": 1, "image": "page/p001-t1.png", "reading": "page/p001-t1.musicxml"}]}]}, f)
            assemble.main(self.tmp.name)
            review.review(self.tmp.name)
            with open(os.path.join(self.tmp.name, "out", "review.json"), encoding="utf-8") as f:
                rev = json.load(f)
            found = [i for i in rev["items"] if "part" not in i and i["kind"] == "bar"]
            self.assertEqual([([r["code"] for r in i["reasons"]], i["risk"], i["bar"]) for i in found],
                             listed, pr)

    def test_a_note_the_reader_put_on_the_staff_of_its_notehead_says_so_under_its_own_name(self):
        moved = "<!-- check: pr=0.99 pp=0.95 head=own off=0 staff=head -->"
        q = lambda step, x: note(step, 3, 4, 1, 1, pos=(x, 50))
        sharp = q("G", 10).replace("<octave>", "<alter>1</alter><octave>").replace("</note>", moved + "</note>")
        _score, bars = self.job([parts(single([sharp, q("A", 60)], clef="F", line=4))], layout="asis")
        self.assertEqual([(s["codes"], s["note"]) for s in bars["bars"][0]["signals"]],
                         [(["homr.staff_moved"], "G#3")])
        self.assertEqual(bars["bars"][1]["signals"], [])

    def test_a_clef_whose_8_was_not_seen_on_every_line_is_listed(self):
        q = lambda step, x: note(step, 4, 4, 1, 1, pos=(x, 50))
        for comment, listed in (("octave=-1 seen=1/2 near=0", True), ("octave=-1 seen=2/2 near=0", False),
                                ("octave=0 seen=0/2 near=1", True), ("octave=0 seen=0/4 near=0", False)):
            text = parts(single([q("G", 10), q("A", 60)])).replace("</clef>", f"<!-- check: {comment} --></clef>")
            with open(os.path.join(self.tmp.name, "page/p001-t1.musicxml"), "w", encoding="utf-8") as f:
                f.write(text)
            with open(os.path.join(self.tmp.name, "job.json"), "w", encoding="utf-8") as f:
                json.dump({"title": "", "layout": "asis", "part_names": [], "pages": [{"page": 1, "takes": [
                    {"take": 1, "image": "page/p001-t1.png", "reading": "page/p001-t1.musicxml"}]}]}, f)
            assemble.main(self.tmp.name)
            review.review(self.tmp.name)
            with open(os.path.join(self.tmp.name, "out", "review.json"), encoding="utf-8") as f:
                rev = json.load(f)
            found = [(i["part"], i["bar"], i["risk"]) for i in rev["items"]
                     if i["reasons"][0]["code"] == "attr.clef_uncertain"]
            self.assertEqual(found, [("P1", 1, 0.3)] if listed else [], comment)

    def test_a_page_the_reader_doubts_much_of_suggests_another_photo(self):
        unsure = "<!-- check: pr=0.99 pp=0.40 head=shared off=2 -->"
        q = lambda step, x, doubt: note(step, 4, 4, 1, 1, pos=(x, 50)).replace("</note>", (unsure if doubt else "") + "</note>")
        for doubted, suggested in ((4, True), (3, False)):
            text = parts(single([q("G", 10 + 50 * i, i < doubted) for i in range(8)]))
            with open(os.path.join(self.tmp.name, "page/p001-t1.musicxml"), "w", encoding="utf-8") as f:
                f.write(text)
            with open(os.path.join(self.tmp.name, "job.json"), "w", encoding="utf-8") as f:
                json.dump({"title": "", "layout": "asis", "risk_source": "bench/synth", "part_names": [], "pages": [{"page": 1, "takes": [
                    {"take": 1, "image": "page/p001-t1.png", "reading": "page/p001-t1.musicxml"}]}]}, f)
            assemble.main(self.tmp.name)
            review.review(self.tmp.name)
            with open(os.path.join(self.tmp.name, "out", "review.json"), encoding="utf-8") as f:
                rev = json.load(f)
            pages = [i for i in rev["items"] if i["kind"] == "page"]
            self.assertEqual([i["reasons"][0]["code"] for i in pages],
                             ["image.retake_suggested"] if suggested else [], doubted)

    def test_takes_with_another_layout_are_reported_not_compared(self):
        q = lambda step: note(step, 4, 2, 1, 1)
        score, bars, _ = self.two_takes(parts(single([q("G") + q("A")])),
                                        parts(single([q("G") + q("A"), q("B") + q("C")])))
        self.assertEqual(score.bars, [1])
        self.assertEqual([f["code"] for f in bars["flags"]], ["vote.takes_disagree"])


class SecondReader(unittest.TestCase):
    def test_a_system_where_the_second_reader_sees_more_staffs_lists_the_parts_not_read(self):
        from types import SimpleNamespace as NS
        from unittest import mock
        with tempfile.TemporaryDirectory() as tmp:
            open(os.path.join(tmp, "second.mxl"), "w").close()
            bars = lambda n: [NS(evs=[]) for _ in range(n)]
            score = [NS(nstaves=1, bars=bars(4)), NS(nstaves=1, bars=bars(4))]
            row = lambda part, bar, system, shown=True: {"page": 1, "system": system, "part": part,
                                                          "bar": bar, "shown": shown}
            # system 0 was read with one staff (part 1, bars 1-2), system 1 with two (bars 3-4)
            rows = [row(1, 1, 0), row(1, 2, 0), row(2, 1, None, False), row(2, 2, None, False),
                    row(1, 3, 1), row(1, 4, 1), row(2, 3, 1), row(2, 4, 1)]
            job = {"pages": [{"page": 1, "takes": [{"take": 1, "second": ["second.mxl"],
                                                    "second_engine": "Audiveris"}]}]}
            flags = []
            two_staffs = [[(), ()], [(), ()]]              # a system: two staffs of two empty bars
            with mock.patch.object(assemble.vote, "second_systems", return_value=[two_staffs, two_staffs]):
                report = assemble._second_reader(score, rows, job, tmp, 2, flags)
        self.assertEqual(report["agreement"], {"P1": 1.0, "P2": 1.0})
        self.assertEqual([(f["code"], f.get("part"), f.get("bar"), f.get("risk")) for f in flags],
                         [("vote.second_reader_layout", None, None, None),
                          ("layout.part_not_read", 2, 1, 0.6), ("layout.part_not_read", 2, 2, 0.6)])
        self.assertEqual([("system_disputed" in r, "second" in r) for r in rows],
                         [(True, False)] * 2 + [(False, False)] * 2 + [(False, True)] * 4)


def single(measures, clef="G", line=2, divisions=2, time=(2, 4)):
    """A one-staff part as its own MusicXML file."""
    head = (f"<attributes><divisions>{divisions}</divisions><key><fifths>1</fifths></key>"
            f"<time><beats>{time[0]}</beats><beat-type>{time[1]}</beat-type></time>"
            f"<clef><sign>{clef}</sign><line>{line}</line></clef></attributes>")
    return "".join(f'<measure number="{i + 1}">{head if i == 0 else ""}{m}</measure>'
                   for i, m in enumerate(measures))


def parts(*bodies):
    plist = "".join(f'<score-part id="P{i + 1}"><part-name>Voice</part-name></score-part>'
                    for i in range(len(bodies)))
    return ('<?xml version="1.0"?><score-partwise version="4.0"><part-list>' + plist
            + "</part-list>" + "".join(f'<part id="P{i + 1}">{b}</part>' for i, b in enumerate(bodies))
            + "</score-partwise>")


class Sections(Assemble):
    def sectioned_job(self, first, second, *more, **options):
        """One page that homr read in two (or more) sections with different staff counts."""
        page_dir = os.path.join(self.tmp.name, "page")
        names = ["p001-t1.musicxml"] + [f"p001-t1.{k}.musicxml" for k in range(2, 3 + len(more))]
        for name, text in zip(names, (first, second, *more)):
            with open(os.path.join(page_dir, name), "w", encoding="utf-8") as f:
                f.write(text)
        with open(os.path.join(page_dir, "p001-t1.layout.json"), "w", encoding="utf-8") as f:
            json.dump({"version": 1, "systems": [],
                       "sections": [{"file": name, "systems": []} for name in names]}, f)
        spec = {"title": "", "layout": "asis", "part_names": [], "pages": [{"page": 1, "takes": [
            {"take": 1, "image": "page/p001-t1.png", "reading": "page/p001-t1.musicxml",
             "layout": "page/p001-t1.layout.json", "sha256": "cd" * 32}]}]}
        spec.update(options)
        with open(os.path.join(self.tmp.name, "job.json"), "w", encoding="utf-8") as f:
            json.dump(spec, f)
        assemble.main(self.tmp.name)
        review.review(self.tmp.name)
        out = os.path.join(self.tmp.name, "out")
        with open(os.path.join(out, "bars.json"), encoding="utf-8") as f:
            bars = json.load(f)
        with open(os.path.join(out, "review.json"), encoding="utf-8") as f:
            return musicxml.read(os.path.join(out, "score.musicxml")), bars, json.load(f)

    def manifest_ids(self):
        with open(os.path.join(self.tmp.name, "out", "manifest.json"), encoding="utf-8") as f:
            man = json.load(f)
        return {b["id"]: sorted((n["step"], n["octave"]) for n in b["notes"] if not n["rest"])
                for key in ("pages", "empty") for pg in man.get(key, []) for b in pg["bars"]}

    def test_rows_move_with_the_parts_when_a_later_section_has_more_staffs(self):
        # two staffs, then three: the second staff becomes part 3 (outer staffs stay outer). The rows of
        # the bars placed before name parts by number and must follow, or the manifest loses the bar of
        # part 3 (hay-pfs: 883 bars that were read, 26 Dec 2026)
        q = lambda step, octave, pos: note(step, octave, 2 * D, 1, 1, pos=pos)
        two = parts(single([q("G", 4, (10, 10))]), single([q("C", 3, (10, 90))], clef="F", line=4))
        three = parts(single([q("A", 4, (10, 210))]), single([q("E", 4, (10, 250))]),
                      single([q("D", 3, (10, 290))], clef="F", line=4))
        _score, bars, _rev = self.sectioned_job(two, three)
        self.assertEqual([(r["part"], r["bar"], r["shown"], r["notes"]) for r in bars["bars"]],
                         [(1, 1, True, 1), (1, 2, True, 1), (2, 2, True, 1), (3, 1, True, 1), (3, 2, True, 1)])
        self.assertEqual(self.manifest_ids(), {
            "P1/s1/b1": [("G", 4)], "P3/s1/b1": [("C", 3)],
            "P1/s1/b2": [("A", 4)], "P2/s1/b2": [("E", 4)], "P3/s1/b2": [("D", 3)]})

    def test_rows_are_split_with_a_two_staff_part(self):
        # a part of two staffs, then three single staffs: the part becomes two parts (and the lower one
        # part 3); its row becomes one row per staff, each with its own notes and place
        three = parts(*(single([note(step, octave, 2 * D, 1, 1, pos=(10, y))], clef=clef, line=line)
                        for step, octave, y, clef, line in (("A", 5, 210, "G", 2), ("E", 4, 250, "G", 2),
                                                             ("D", 3, 290, "F", 4))))
        _score, bars, _rev = self.sectioned_job(page([BAR1]), three)
        rows = {(r["part"], r["bar"]): r for r in bars["bars"]}
        self.assertEqual(sorted(rows), [(1, 1), (1, 2), (2, 2), (3, 1), (3, 2)])
        self.assertEqual([rows[k]["notes"] for k in ((1, 1), (3, 1))], [4, 3])
        self.assertEqual([rows[k]["bbox"] for k in ((1, 1), (3, 1))], [[10, 10, 10, 30], [10, 90, 12, 110]])
        ids = self.manifest_ids()
        self.assertEqual(ids["P1/s1/b1"], [("A", 4), ("B", 4), ("F", 4), ("G", 4)])
        self.assertEqual(ids["P3/s1/b1"], [("C", 4), ("D", 4), ("F", 3)])
        self.assertEqual(len(ids), 5)

    def test_flags_move_with_the_parts(self):
        # the second staff has one bar where the first has two: the flag names part 2, which is part 3
        # once the three-staff section came
        q = lambda step, octave: note(step, octave, 2 * D, 1, 1, pos=(10, 10))
        two = parts(single([q("G", 4), q("A", 4)]), single([q("C", 3)], clef="F", line=4))
        three = parts(single([q("A", 4)]), single([q("E", 4)]), single([q("D", 3)], clef="F", line=4))
        _score, bars, _rev = self.sectioned_job(two, three)
        self.assertEqual([(f["code"], f.get("part")) for f in bars["flags"]],
                         [("layout.barcount_mismatch", 3), ("layout.staff_count_changes", None)])

    def test_a_flag_on_a_part_of_two_staffs_is_said_for_both(self):
        # a part of two staffs with one bar beside a staff with two: the flag names part 1. Four single
        # staffs follow: the part becomes parts 1 and 2 and both were filled with rests, so both are named
        # (and the single staff, part 2 before, is part 3, then part 4 among the four)
        q = lambda step, octave: note(step, octave, 2 * D, 1, 1, pos=(10, 10))
        head = ('<attributes><divisions>2</divisions><key><fifths>-2</fifths></key><time><beats>2</beats>'
                '<beat-type>4</beat-type></time><staves>2</staves><clef number="1"><sign>G</sign><line>2</line>'
                '</clef><clef number="2"><sign>F</sign><line>4</line></clef></attributes>')
        first = parts(f'<measure number="1">{head}{BAR1}</measure>', single([q("G", 4), q("A", 4)]))
        four = parts(*(single([q(step, 4)]) for step in "CDEF"))
        _score, bars, _rev = self.sectioned_job(first, four)
        flags = [(f["code"], f.get("part")) for f in bars["flags"]]
        self.assertEqual(flags, [("layout.barcount_mismatch", 1), ("layout.barcount_mismatch", 2),
                                 ("layout.staff_count_changes", None)])
        self.assertEqual(sorted({r["part"] for r in bars["bars"] if r["bar"] == 1 and r["notes"]}), [1, 2, 4])

    def test_a_staff_the_page_did_not_print_is_not_shown(self):
        # a part of two staffs, then the same part read with one staff, then three single staffs: when the
        # part becomes two parts, the lower one has nothing in the second bar. Its row there must not say
        # "shown" (the page would count a bar it does not have; shown with no notes is an empty bar read)
        one = parts(single([note("C", 5, 2 * D, 1, 1, pos=(10, 10))]))
        three = parts(*(single([note(step, 4, 2 * D, 1, 1, pos=(10, y))]) for step, y in (("C", 10), ("D", 50), ("E", 90))))
        _score, bars, _rev = self.sectioned_job(page([BAR1]), one, three)
        rows = {(r["part"], r["bar"]): r for r in bars["bars"]}
        self.assertEqual(sorted(rows), [(1, 1), (1, 2), (1, 3), (2, 3), (3, 1), (3, 2), (3, 3)])
        self.assertEqual([(rows[k]["shown"], rows[k]["notes"]) for k in ((1, 2), (3, 2))], [(True, 1), (False, 0)])
        self.assertEqual([(rows[k]["shown"], rows[k]["notes"]) for k in ((1, 1), (3, 1))], [(True, 4), (True, 3)])
        ids = self.manifest_ids()
        self.assertEqual(ids["P1/s1/b2"], [("C", 5)])
        self.assertNotIn("P3/s1/b2", {k for k, v in ids.items() if v})

    def test_a_printed_staff_without_notes_stays_shown(self):
        # the part was read with two staffs and the engine wrote nothing for the lower one in bar 2: the
        # staff is on the page, so its row is an empty bar read (shown, no notes), not a bar the page lacks
        upper_only = note("C", 5, 2 * D, 1, 1, pos=(10, 10))
        three = parts(*(single([note(step, 4, 2 * D, 1, 1, pos=(10, y))]) for step, y in (("C", 10), ("D", 50), ("E", 90))))
        _score, bars, _rev = self.sectioned_job(page([BAR1, upper_only]), three)
        rows = {(r["part"], r["bar"]): r for r in bars["bars"]}
        self.assertEqual([(rows[k]["shown"], rows[k]["notes"]) for k in ((1, 2), (3, 2))], [(True, 1), (True, 0)])

    def test_a_filled_bar_is_shown_alike_on_both_staffs(self):
        # a part of two staffs one bar short of its neighbour is filled with a rest; when it becomes two
        # parts, the filled bar says the same for either staff (there is no reading to tell them apart)
        q = lambda step, octave: note(step, octave, 2 * D, 1, 1, pos=(10, 10))
        head = ('<attributes><divisions>2</divisions><key><fifths>-2</fifths></key><time><beats>2</beats>'
                '<beat-type>4</beat-type></time><staves>2</staves><clef number="1"><sign>G</sign><line>2</line>'
                '</clef><clef number="2"><sign>F</sign><line>4</line></clef></attributes>')
        first = parts(f'<measure number="1">{head}{BAR1}</measure>', single([q("G", 4), q("A", 4)]))
        four = parts(*(single([q(step, 4)]) for step in "CDEF"))
        _score, bars, _rev = self.sectioned_job(first, four)
        rows = {(r["part"], r["bar"]): r for r in bars["bars"]}
        self.assertEqual((rows[(1, 2)]["shown"], rows[(2, 2)]["shown"]), (True, True))

    def test_take_and_layout_stay_with_both_staffs(self):
        # _flatten copies the bars (split_staves): the take of a bar is on the row of either staff
        three = parts(*(single([note(step, 4, 2 * D, 1, 1)]) for step in "CDE"))
        _score, bars, _rev = self.sectioned_job(page([BAR1]), three)
        self.assertEqual([(r["part"], r["take"], r["page"]) for r in bars["bars"] if r["bar"] == 1 and r["shown"]],
                         [(1, 1, 1), (3, 1, 1)])

    def test_sections_with_different_staff_counts_are_joined_and_flagged(self):
        q = lambda step, octave, voice=1: note(step, octave, D, voice, 1)
        three = parts(single([q("G", 4) + q("A", 4)]), single([q("E", 4) + q("E", 4)]),
                      single([note("C", 3, 2 * D, 1, 1, rest=True)], clef="F", line=4))
        score, bars, rev = self.sectioned_job(three, page([BAR1, BAR2]))
        self.assertEqual((score.bars, score.staves), ([3, 3, 3], [1, 1, 1]))
        # the two staffs of the second section became the outer parts; the middle one rests
        self.assertEqual([n.midi for n in score.notes if n.part == 1 and n.bar > 0], [None, None])
        self.assertEqual(sorted({n.midi for n in score.notes if n.part == 2 and n.bar == 1}), [53, 60, 62])
        self.assertEqual([(f["code"], f["bar"]) for f in bars["flags"]], [("layout.staff_count_changes", 2)])
        listed = {(i["part"], i["bar"]) for i in rev["items"] if i.get("part")}
        self.assertNotIn(("P2", 2), listed)             # a part the page does not show
        self.assertIn(("P2", 1), listed)
        self.assertEqual(rev["items"][0]["reasons"][0]["code"], "layout.staff_count_changes")
        with open(os.path.join(self.tmp.name, "out", "score.json"), encoding="utf-8") as f:
            inferred = json.load(f)
        self.assertEqual(inferred["joins"], [{"bar": 2, "page": 1, "before": 3, "after": 2,
                                              "slots": [0, 2], "source": "guess"}])
        self.assertEqual([p["clefs"] for p in inferred["parts"]], [["G2"], ["G2"], ["F4"]])
        # told which parts the two staffs are, the service does not guess and does not flag
        score, bars, rev = self.sectioned_job(three, page([BAR1, BAR2]), joins={"2": [0, 1]})
        self.assertEqual(bars["flags"], [])
        self.assertEqual(sorted({n.midi for n in score.notes if n.part == 1 and n.bar == 1}), [53, 60, 62])
        self.assertEqual([n.midi for n in score.notes if n.part == 2 and n.bar > 0], [None, None])

    def test_a_guessed_time_signature_gives_way_to_the_one_that_fits(self):
        q = lambda step: note(step, 4, 2, 1, 1)
        first = parts(single([q("G"), q("A") + q("B") + q("C") + q("D"), q("E") + q("F") + q("G") + q("A")],
                             time=(3, 4)))
        second = parts(single([q("G") + q("A") + q("B") + q("C")], time=(4, 4)),
                       single([q("E") + q("E") + q("E") + q("E")], time=(4, 4)))
        score, bars, _ = self.sectioned_job(first, second)
        self.assertEqual([(a.bar, a.value) for a in score.attrs if a.kind == "time" and a.part == 0],
                         [(0, "4/4")])
        self.assertIn("attr.time_uncertain", [f["code"] for f in bars["flags"]])

    def test_the_readers_own_doubts_order_the_list_and_name_the_note(self):
        doubtful = note("A", 3, D, 1, 1, pos=(40, 60)).replace(
            "</note>", "<!-- check: pr=0.99 pp=0.51 head=shared off=2 --></note>")
        fine = note("F", 3, D, 1, 1, pos=(80, 60)).replace(
            "</note>", "<!-- check: pr=0.99 pp=0.97 head=own off=0 --></note>")
        one = parts(single([fine + fine, doubtful + fine], clef="F", line=4))
        _, bars, rev = self.sectioned_job(one, one)
        top = rev["items"][0]
        self.assertEqual((top["part"], top["bar"], top["id"]), ("P1", 2, "r0002"))
        self.assertEqual([r["code"] for r in top["reasons"]],
                         ["homr.head_shared", "homr.pitch_off_head", "homr.pitch_unsure", "vote.unverified"])
        self.assertEqual((top["reasons"][0]["note"], top["reasons"][0]["x"]), ("A3", 40))
        # the risk is the model's probability: higher than that of the bar the reader
        # was sure of, which is below the mark; both rest on an assumed base rate
        calm = rev["items"][-1]["risk"]
        self.assertGreater(top["risk"], 4 * calm)
        self.assertLess(calm, review.MARK_RISK)
        self.assertEqual(rev["summary"]["calibration"], "pooled")
        self.assertIn("assumed", rev["summary"]["risk_meaning"])

    def test_a_repeat_sign_at_the_end_of_a_line_before_a_new_key_closes_a_piece(self):
        """A song that is sung round and round ends with a repeat sign, not a closing barline."""
        q = lambda step: note(step, 4, 2, 1, 1)
        start = '<barline location="left"><repeat direction="forward"/></barline>'
        end = '<barline location="right"><repeat direction="backward"/></barline>'
        new_key = "<attributes><key><fifths>3</fifths></key></attributes>"
        new_line = '<print new-system="yes"/>'
        for lead, pieces in ((new_line + new_key, [(1, 1, 1), (2, 1, 2), (3, 2, 1), (4, 2, 2)]),
                             (new_key, [(1, 1, 1), (2, 1, 2), (3, 1, 3), (4, 1, 4)]),       # inside a line: a new section
                             (new_line, [(1, 1, 1), (2, 1, 2), (3, 1, 3), (4, 1, 4)])):     # the same key: the piece goes on
            # an upbeat, a repeated bar; then the same again
            one = parts(single([q("G"), start + q("A") + q("B") + end,
                                lead + q("D"), start + q("E") + q("F") + end], clef="F", line=4))
            score, bars, rev = self.sectioned_job(one, parts(single([q("D") + q("E")], clef="F", line=4)))
            self.assertEqual([(r["bar"], r.get("piece", 1), r.get("piece_bar", r["bar"]))
                              for r in bars["bars"]][:4], pieces, lead)
            listed = [(i["bar"], r["code"]) for i in rev["items"] for r in i["reasons"]
                      if r["code"].startswith(("layout.", "attr.barline"))]
            # the repeat signs are what the page has: none of the four is listed
            self.assertEqual(listed, [(3, "layout.new_piece")] if pieces[2][1] == 2 else [], lead)
        left = [(a.bar, a.value, a.left) for a in score.attrs if a.kind == "barline"]
        self.assertEqual(left[:4], [(1, "repeat-forward", True), (1, "repeat-backward", False),
                                    (3, "repeat-forward", True), (3, "repeat-backward", False)])

    def test_a_closing_barline_before_a_new_key_is_reported_as_a_new_piece(self):
        q = lambda step: note(step, 4, 2, 1, 1)
        end = '<barline location="right"><bar-style>light-heavy</bar-style></barline>'
        new_key = "<attributes><key><fifths>2</fifths></key></attributes>"
        one = parts(single([q("G") + q("A") + end, new_key + q("D") + q("E")], clef="F", line=4))
        score, bars, rev = self.sectioned_job(one, parts(single([q("D") + q("E")], clef="F", line=4)))
        self.assertEqual([(i["bar"], i["reasons"][0]["code"]) for i in rev["items"]
                          if i["reasons"][0]["code"].startswith("layout.")], [(2, "layout.new_piece")])
        out = os.path.join(self.tmp.name, "out")
        first, second = (musicxml.read(os.path.join(out, f"piece-{n}.musicxml")) for n in (1, 2))
        self.assertEqual((score.bars, first.bars, second.bars), ([3], [1], [2]))
        # the second piece starts with the clef that was in force and with its own key
        self.assertEqual(sorted((a.kind, a.value) for a in second.attrs if a.bar == 0),
                         [("clef", "F4"), ("key", "2"), ("time", "2/4")])
        self.assertEqual([(r["bar"], r["piece"], r["piece_bar"]) for r in bars["bars"]],
                         [(1, 1, 1), (2, 2, 1), (3, 2, 2)])
        self.assertEqual({(i["bar"], i["piece"], i["piece_bar"]) for i in rev["items"] if "piece" in i},
                         {(1, 1, 1), (2, 2, 1), (3, 2, 2)})


def staff_lines(top):
    return {"space": 10, "grand": False,
            "lines": [[[0, top + 10 * k], [400, top + 10 * k]] for k in range(5)]}


class ToldStaves(Assemble):
    """A job made from a work manifest names the part of every staff of a page."""

    def told_job(self, files, systems, **options):
        """One page; files: [(MusicXML text, [systems of the page it holds])],
        systems: staffs per system as the reader found them."""
        page_dir = os.path.join(self.tmp.name, "page")
        sections = []
        for k, (text, held) in enumerate(files):
            name = "p001-t1.musicxml" if k == 0 else f"p001-t1.{k + 1}.musicxml"
            with open(os.path.join(page_dir, name), "w", encoding="utf-8") as f:
                f.write(text)
            sections.append({"file": name, "systems": held})
        top, layout = 0, []
        for n in systems:
            layout.append({"barlines": [], "staffs": [staff_lines(top + 100 * i) for i in range(n)]})
            top += 100 * n
        with open(os.path.join(page_dir, "p001-t1.layout.json"), "w", encoding="utf-8") as f:
            json.dump({"version": 1, "systems": layout, "sections": sections}, f)
        spec = {"title": "", "layout": "asis", "part_names": ["Ob", "S", "B"], "pages": [
            {"page": 1, "takes": [{"take": 1, "image": "page/p001-t1.png",
                                   "reading": "page/p001-t1.musicxml",
                                   "layout": "page/p001-t1.layout.json", "sha256": "ef" * 32}]}]}
        then = options.pop("then", None)
        if then is not None:               # a second page that the job does not name the staffs of
            with open(os.path.join(page_dir, "p002-t1.musicxml"), "w", encoding="utf-8") as f:
                f.write(then)
            spec["pages"].append({"page": 2, "takes": [{"take": 1, "image": "page/p002-t1.png",
                                                        "reading": "page/p002-t1.musicxml", "sha256": "ab" * 32}]})
        spec.update(options)
        with open(os.path.join(self.tmp.name, "job.json"), "w", encoding="utf-8") as f:
            json.dump(spec, f)
        assemble.main(self.tmp.name)
        review.review(self.tmp.name)
        out = os.path.join(self.tmp.name, "out")
        with open(os.path.join(out, "bars.json"), encoding="utf-8") as f:
            bars = json.load(f)
        with open(os.path.join(out, "review.json"), encoding="utf-8") as f:
            return musicxml.read(os.path.join(out, "score.musicxml")), bars, json.load(f)

    def q(self, step, octave):
        return note(step, octave, D, 1, 1)

    def test_a_system_the_reader_cut_in_two_is_given_to_the_told_parts(self):
        q = self.q
        upper = parts(single([q("G", 4) + q("A", 4), q("B", 4) + q("B", 4)]),          # S
                      single([q("C", 5) + q("C", 5), q("C", 5) + q("C", 5)]))          # an empty staff
        lower = parts(single([q("C", 3) + q("D", 3), q("E", 3) + q("E", 3)], clef="F", line=4))
        # the page prints S, a staff that is no part, B; the oboe is not on this page
        score, bars, rev = self.told_job([(upper, [0]), (lower, [1])], [2, 1],
                                         staves={"1": [[1, None, 2]]})
        self.assertEqual((score.bars, score.names), ([2, 2, 2], ["Ob", "S", "B"]))
        self.assertEqual([n.midi for n in score.notes if n.part == 0], [None, None])
        self.assertEqual([n.midi for n in score.notes if n.part == 1], [67, 69, 71, 71])
        self.assertEqual([n.midi for n in score.notes if n.part == 2], [48, 50, 52, 52])
        self.assertEqual(bars["flags"], [])
        self.assertEqual([r["shown"] for r in bars["bars"] if r["part"] == 1], [False, False])

    def test_a_told_page_and_then_a_page_with_more_staffs(self):
        # page 1: the job names its staffs (S, B; the oboe rests), B has one bar where S has two. Page 2 is
        # not told and has four staffs: the three parts get places among four (outer stay outer), and the
        # rows and flags of page 1 follow: B is part 4 everywhere
        q = self.q
        two = parts(single([q("G", 4) + q("A", 4), q("B", 4) + q("B", 4)]),
                    single([q("C", 3) + q("D", 3)], clef="F", line=4))
        four = parts(*(single([q(step, octave) + q(step, octave)]) for step, octave in
                       (("C", 6), ("D", 5), ("E", 4), ("F", 3))))
        score, bars, rev = self.told_job([(two, [0])], [2], staves={"1": [[1, 2]]}, then=four)
        self.assertEqual(score.bars, [3, 3, 3, 3])
        rows = {(r["part"], r["bar"]): r for r in bars["bars"]}
        self.assertEqual([(k, rows[k]["shown"], rows[k]["notes"]) for k in sorted(rows) if k[1] == 1],
                         [((1, 1), False, 0), ((2, 1), True, 2), ((4, 1), True, 2)])
        self.assertEqual([(f["code"], f.get("part"), f.get("bar")) for f in bars["flags"]],
                         [("layout.barcount_mismatch", 4, None), ("layout.bar_misplaced", 4, 1),
                          ("layout.bar_misplaced", 4, 2), ("layout.staff_count_changes", None, 3)])
        with open(os.path.join(self.tmp.name, "out", "manifest.json"), encoding="utf-8") as f:
            man = json.load(f)
        ids = {b["id"]: sorted((n["step"], n["octave"]) for n in b["notes"] if not n["rest"])
               for key in ("pages", "empty") for pg in man.get(key, []) for b in pg["bars"]}
        self.assertEqual(ids["P2/s1/b1"], [("A", 4), ("G", 4)])
        self.assertEqual(ids["P4/s1/b1"], [("C", 3), ("D", 3)])
        self.assertEqual(ids["P4/s1/b3"], [("F", 3), ("F", 3)])
        risky = {(i["part"], i["bar"]) for i in rev["items"] if i.get("risk") == 0.9}
        self.assertEqual(risky, {("P4", 1), ("P4", 2)})

    def test_a_page_whose_staffs_do_not_add_up_is_not_used_and_every_bar_is_listed(self):
        q = self.q
        two = parts(single([q("G", 4) + q("A", 4)]), single([q("C", 3) + q("D", 3)], clef="F", line=4))
        score, bars, rev = self.told_job([(two, [0])], [2], staves={"1": [[0, 1, 2]]},
                                         page_bars={"1": [3]})
        self.assertEqual(score.bars, [3, 3, 3])
        self.assertEqual({n.midi for n in score.notes}, {None})
        self.assertEqual(bars["flags"][0]["code"], "layout.staves_not_as_told")
        listed = {(i["part"], i["bar"]): i for i in rev["items"] if i.get("part")}
        self.assertEqual(len(listed), 9)
        self.assertEqual({(i["risk"], i["reasons"][0]["code"]) for i in listed.values()},
                         {(0.9, "layout.page_not_read")})

    def test_a_staff_with_another_number_of_bars_is_cut_to_its_system_and_listed(self):
        q = self.q
        three = parts(single([q("G", 4) + q("A", 4), q("B", 4) + q("B", 4)]),
                      single([q("E", 4) + q("E", 4), q("E", 4) + q("E", 4), q("F", 4) + q("F", 4)]),
                      single([q("C", 3) + q("D", 3), q("E", 3) + q("E", 3)], clef="F", line=4))
        score, bars, rev = self.told_job([(three, [0])], [3], staves={"1": [[0, 1, 2]]})
        self.assertEqual(score.bars, [2, 2, 2])
        codes = [(f["code"], f.get("part"), f.get("bar")) for f in bars["flags"]]
        self.assertEqual(codes, [("layout.barcount_mismatch", 2, None),
                                 ("layout.bar_misplaced", 2, 1), ("layout.bar_misplaced", 2, 2)])
        risky = {(i["part"], i["bar"]) for i in rev["items"] if i.get("risk") == 0.9}
        self.assertEqual(risky, {("P2", 1), ("P2", 2)})

    def test_systems_of_another_piece_on_the_page_are_skipped(self):
        q = self.q
        mine = parts(single([q("G", 4) + q("A", 4)]), single([q("C", 3) + q("D", 3)], clef="F", line=4))
        other = parts(single([q("D", 5) + q("D", 5), q("D", 5) + q("D", 5)]))
        score, bars, rev = self.told_job([(mine, [0]), (other, [1, 2])], [2, 1, 1],
                                         staves={"1": [[1, 2], "skip"]})
        self.assertEqual(score.bars, [1, 1, 1])
        self.assertEqual([n.midi for n in score.notes if n.part == 1], [67, 69])
        self.assertEqual(bars["flags"], [])

    def test_a_song_below_another_in_one_file_is_cut_out_with_its_clef_key_and_divisions(self):
        # two songs on a photo, read into one file: a system each, three bars in all,
        # and the barlines of the layout do not say where the second system starts
        q = self.q
        new = ('<print new-system="yes"/><attributes><key><fifths>-1</fifths></key>'
               "<time><beats>3</beats><beat-type>4</beat-type></time></attributes>")
        both = parts(single([q("D", 5) + q("D", 5), q("D", 5) + q("D", 5),
                             new + q("G", 4) + q("A", 4) + q("B", 4)], divisions=D),
                     single([q("D", 3) + q("D", 3), q("D", 3) + q("D", 3),
                             new + q("C", 3) + q("D", 3) + q("E", 3)], clef="F", line=4))
        score, bars, rev = self.told_job([(both, [0, 1])], [2, 2], staves={"1": ["skip", [1, 2]]})
        self.assertEqual((score.bars, bars["flags"]), ([1, 1, 1], []))
        mine = [n for n in score.notes if n.part == 1]
        self.assertEqual([(n.midi, n.onset, n.dur) for n in mine],
                         [(67, F(0), F(1)), (69, F(1), F(1)), (71, F(2), F(1))])
        first = {(a.part, a.kind): a.value for a in score.attrs if a.bar == 0}
        self.assertEqual((first[(1, "clef")], first[(2, "clef")], first[(1, "key")], first[(1, "time")]),
                         ("G2", "F4", "-1", "3/4"))

    def test_a_one_staff_system_in_a_file_of_two_staff_systems_is_the_part_that_has_its_notes(self):
        # a solo line above a choir setting; the reader wrote both systems into one file
        q = self.q
        rest = note("C", 4, 2 * D, 1, 1, rest=True)
        new = '<print new-system="yes"/>'
        both = parts(single([q("G", 4) + q("A", 4), new + q("B", 4) + q("B", 4)]),
                     single([rest, new + q("C", 3) + q("D", 3)], clef="F", line=4))
        score, bars, rev = self.told_job([(both, [0, 1])], [1, 2], staves={"1": [[0], [1, 2]]})
        self.assertEqual((score.bars, bars["flags"]), ([2, 2, 2], []))
        self.assertEqual([[n.midi for n in score.notes if n.part == p] for p in range(3)],
                         [[67, 69, None], [None, 71, 71], [None, 48, 50]])
        # the piano alone before the voice comes in: the lower part of the file
        piano = parts(single([rest, new + q("B", 4) + q("B", 4)]),
                      single([q("C", 3) + q("D", 3), new + q("E", 3) + q("E", 3)], clef="F", line=4))
        score, bars, rev = self.told_job([(piano, [0, 1])], [1, 2], staves={"1": [[2], [1, 2]]})
        self.assertEqual([[n.midi for n in score.notes if n.part == p] for p in range(3)],
                         [[None, None], [None, 71, 71], [48, 50, 52, 52]])
        # with notes on the lower staff of the one-staff system the page cannot be as told
        odd = parts(single([q("G", 4) + q("A", 4), new + q("B", 4) + q("B", 4)]),
                    single([q("E", 3) + q("E", 3), new + q("C", 3) + q("D", 3)], clef="F", line=4))
        score, bars, rev = self.told_job([(odd, [0, 1])], [1, 2], staves={"1": [[0], [1, 2]]})
        self.assertEqual(bars["flags"][0]["code"], "layout.staves_not_as_told")


if __name__ == "__main__":
    unittest.main()
