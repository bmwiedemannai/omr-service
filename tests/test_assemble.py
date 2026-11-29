"""Unit tests for the assemble and review stages."""
import json
import os
import sys
import tempfile
import unittest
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

    def test_a_page_without_a_reading_is_flagged_and_the_rest_assembled(self):
        score, bars = self.job([page([BAR1]), None])
        self.assertEqual(score.bars, [1, 1])
        self.assertEqual([(f["code"], f["page"]) for f in bars["flags"]], [("engine.failed", 2)])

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


if __name__ == "__main__":
    unittest.main()
