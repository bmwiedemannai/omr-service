"""Unit tests for omrpipe/support.py: the readers' word in the review list."""
import json
import os
import sys
import unittest
from fractions import Fraction as F

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from omrpipe import fix, review, support  # noqa: E402
from test_assemble import BAR1, BAR2, Assemble, page  # noqa: E402

HOMR, OTHER = "0:69/1 1:71/1", "0:69/1 1:72/1"


def entry(m9=OTHER, v4=OTHER, head=OTHER, graph=OTHER, fill=True, agrees=False, why=None, opened=(), ties=None, ctx="treble/-2"):
    ops = {}
    for name, text in (("m9", m9), ("v4", v4), ("head", head), ("graph", graph)):
        if text is not None:
            ops[name] = {"reading": text, "reading_t": ties or text, "homr": text == HOMR, "conf": 0.9, "ctx": ctx,
                         "open": "voices_fill" if name in opened else None}
    return {"staff": 1, "agrees": agrees, "readers": ops, "checks": {"fill": fill}, "confirm": v4 == HOMR,
            "confirm_fill_ok": True, "fill_ok": fill, "conf": 0.9, "reading": m9 or "R", **({"why": why} if why else {})}


NOTES = [(F(0), 69, F(1)), (F(1), 71, F(1))]


class Rule(unittest.TestCase):
    def test_three_readers_with_the_graph_reader_against_the_reading(self):
        self.assertEqual(support.alternative(entry(), NOTES), (OTHER, ["m9", "v4", "head", "graph"]))
        self.assertEqual(support.alternative(entry(v4="0:60/2"), NOTES), (OTHER, ["m9", "head", "graph"]))

    def test_no_suggestion(self):
        for name, e in {"a reader backs the reading": entry(v4=HOMR),
                        "without the graph reader": entry(graph="0:60/2"),
                        "the graph reader is open": entry(opened=("graph",)),
                        "two only": entry(m9="0:60/2", v4="0:62/2"),
                        "does not fill": entry(fill=False), "fill unknown": entry(fill=None),
                        "rests": entry("R", "R", "R", "R")}.items():
            with self.subTest(name):
                self.assertIsNone(support.alternative(e, NOTES))

    def test_the_reading_in_another_octave_is_no_suggestion(self):
        up = "0:81/1 1:83/1"
        self.assertIsNone(support.alternative(entry(up, up, up, up), NOTES))

    def test_a_bar_read_in_another_clef_is_a_reason_and_no_suggestion(self):
        # G4 A4 B flat 4 in a treble clef are B2 C3 D3 in a bass clef: the same places
        homr = [(F(0), 67, F(1)), (F(1), 69, F(1)), (F(2), 70, F(1))]
        bass = "0:47/1 1:48/1 2:50/1"
        self.assertEqual(support.shift(support.events(bass), homr), -12)
        self.assertIsNone(support.alternative(entry(bass, bass, bass, bass), homr))
        self.assertEqual([r["code"] for r in support.reasons([entry(bass, bass, bass, bass)], homr)],
                         ["reader.none_agrees", "reader.shift"])
        # one note of three on another place, or another rhythm: no shift
        self.assertIsNone(support.shift(support.events("0:67/1 1:69/1 2:74/1"), homr))
        self.assertIsNone(support.shift(support.events("0:47/1 1:48/2"), homr))

    def test_readers_that_only_leave_out_notes_suggest_nothing(self):
        less = "0:69/1"
        self.assertIsNone(support.alternative(entry(less, less, less, less), NOTES))

    def test_a_sharp_more_in_the_key_is_no_shift_to_report(self):
        homr = [(F(0), 72, F(1)), (F(1), 74, F(1))]
        self.assertEqual(support.shift(support.events("0:73/1 1:74/1"), homr), 0)
        self.assertNotIn("reader.shift", [r["code"] for r in support.reasons(
            [entry(*["0:73/1 1:74/1"] * 4)], homr)])

    def test_not_for_a_part_with_two_staffs(self):
        self.assertIsNone(support.suggestion([entry(), dict(entry(), staff=2)], NOTES, {}))


class Line(unittest.TestCase):
    def line(self, reading, *a, **k):
        text, guess = support.line(support.events(reading), *a, **k)
        fix.parse(text)                               # the service takes it
        return text, guess

    def test_spelling_by_key_and_by_the_reading(self):
        self.assertEqual([support.spell(m, 0) for m in (58, 61, 63, 66, 68)], ["Bb3", "C#4", "Eb4", "F#4", "G#4"])
        self.assertEqual(support.spell(70, -2), "Bb4")
        self.assertEqual(support.spell(70, 5), "A#4")
        self.assertEqual(support.spell(59, -7), "Cb4")          # the octave is the letter's
        self.assertEqual(support.spell(60, 7), "B#3")
        self.assertEqual(support.spell(63, 0, {63: "D#4"}), "D#4")

    def test_every_key_spells_every_pitch(self):
        for fifths in range(-7, 8):
            for midi in range(40, 90):
                _pitches, _dur, _tied = fix.parse(support.spell(midi, fifths) + "/1")[0][0]
                step, alter, octave = _pitches[0]
                self.assertEqual(12 * (octave + 1) + support.STEPS[step] + alter, midi)

    def test_rests_ties_and_thirds(self):
        self.assertEqual(self.line("0.5:65/0.5 1:67/1~", -2, length=F(3)), ("r/1/2 F4/1/2 G4/1~ r/1", False))
        self.assertEqual(self.line("0:60/0.333333 0.333333:62/0.333333 0.666667:64/0.333333"),
                         ("C4/1/3 D4/1/3 E4/1/3", False))

    def test_two_voices_on_a_staff(self):
        self.assertEqual(self.line("0:62/1 0:65/1 1:63/1 1:67/1", -2, (), True), ("F4/1 G4/1 | D4/1 Eb4/1", False))
        text, guess = self.line("0:62/1 0:65/1 1:63/1", -2, (), True)
        self.assertEqual((text, guess), ("F4/1 Eb4/1 | D4/1 s/1", True))

    def test_one_voice_has_chords(self):
        self.assertEqual(self.line("0:60/1 0:64/1 1:62/1"), ("C4+E4/1 D4/1", False))


class Correct(unittest.TestCase):
    def test_a_reader_with_the_notes_of_the_score_agrees_whatever_the_file_says(self):
        e = entry(why="need_2_of:x")
        same = [(F(0), 69, F(1)), (F(1), 72, F(1))]
        got = support.correct(e, same)
        self.assertEqual(support.counts([got]), {"agree": 4, "differ": 0, "no_word": 0})
        self.assertEqual(support.reasons([got], same), [])
        self.assertIsNone(support.alternative(got, same))
        self.assertFalse(e["readers"]["m9"]["homr"])                    # the input is left alone

    def test_only_a_no_is_corrected_and_other_reasons_stay(self):
        self.assertIs(support.correct(entry(), NOTES)["readers"]["m9"]["homr"], False)
        self.assertTrue(support.correct(entry(m9=HOMR), [])["readers"]["m9"]["homr"])
        same = [(F(0), 69, F(1)), (F(1), 72, F(1))]
        self.assertEqual([x["code"] for x in support.reasons([support.correct(entry(why="ledger"), same)])],
                         ["reader.ledger"])


class Reasons(unittest.TestCase):
    def codes(self, e):
        return [r["code"] for r in support.reasons([e])]

    def test_each_reason_says_what_left_the_bar_open(self):
        same = dict(m9=HOMR, v4=HOMR, head=HOMR, graph=HOMR)
        self.assertEqual(self.codes(entry(**same, agrees=True)), [])
        self.assertEqual(self.codes(entry(m9=HOMR, v4=HOMR, agrees=True)), [])      # accepted: no doubt
        self.assertEqual(self.codes(entry()), ["reader.none_agrees"])
        self.assertEqual(self.codes(entry(v4=HOMR)), ["reader.differs"])
        for why, code in (("tie:head,graph", "reader.tie"), ("ledger", "reader.ledger"),
                          ("heads", "reader.heads"), ("fill_bad", "reader.fill")):
            self.assertEqual(self.codes(entry(**same, why=why)), [code])
        self.assertEqual(self.codes(entry(m9=HOMR, v4=None, head=None, graph=None, why="need_2_of:x")),
                         ["reader.too_few"])

    def test_the_detail_names_the_readers_and_their_notes(self):
        detail = support.reasons([entry(v4=HOMR)])[0]["detail"]
        self.assertIn("1 of 4 readers", detail)
        self.assertIn("map reader, head reader and graph reader: 0:A4/1 1:C5/1", detail)


class Review(Assemble):
    def reviewed(self, bars, onsets=False, **options):
        self.job([page([BAR1, BAR2])], **options)
        out = os.path.join(self.tmp.name, "out")
        with open(os.path.join(out, "reader.json"), "w", encoding="utf-8") as f:
            json.dump({"version": 1, "pages": [], "bars": bars, **({"onsets": "manifest"} if onsets else {})}, f)
        review.review(self.tmp.name)
        with open(os.path.join(out, "review.json"), encoding="utf-8") as f:
            return json.load(f)

    def bar(self, data, part="P1", bar=1):
        return next(i for i in data["items"] if i["kind"] == "bar" and i.get("part") == part and i["bar"] == bar)

    def test_a_suggestion_is_a_line_the_fixes_option_takes(self):
        # choir: the upper staff of bar 1 is A4 B4 over F4 G4; the readers have C5 for the B
        two = "0:65/1 0:69/1 1:67/1 1:72/1"
        data = self.reviewed({"P1/s1/b1": entry(two, two, two, two)})
        item = self.bar(data)
        self.assertEqual(item["suggestion"]["fix"], "A4/1 C5/1 | F4/1 G4/1")
        self.assertFalse(item["suggestion"]["voices_guessed"])
        self.assertEqual(item["readers"], {"agree": 0, "differ": 4, "no_word": 0})
        self.assertIn("reader.none_agrees", [r["code"] for r in item["reasons"]])
        self.assertEqual((data["summary"]["suggestions"], data["summary"]["readers_agree"]),
                         (1, {"all": 0, "some": 0, "none": 1}))
        score, _ = self.job([page([BAR1, BAR2])], fixes={"P1:1": item["suggestion"]["fix"]})
        self.assertEqual(sorted((n.voice, n.onset, n.midi) for n in score.notes if (n.part, n.bar) == (0, 0)),
                         [("1", F(0), 69), ("1", F(1), 72), ("2", F(0), 65), ("2", F(1), 67)])

    def test_a_reader_job_that_had_the_onsets_is_taken_at_its_word(self):
        # choir, bar 1, upper staff: the score has A4 B4 over F4 G4. A reader job without onsets
        # may have said "differs" of readers that have exactly these notes: the review corrects
        # it. One that compared with the reading's onsets is not corrected a second time.
        same = "0:65/1 0:69/1 1:67/1 1:71/1"
        e = dict(entry(same, same, same, same, why="need_2_of:x"))
        self.assertTrue(all(op["homr"] is False for op in e["readers"].values()))
        old = self.bar(self.reviewed({"P1/s1/b1": e}))
        self.assertEqual(old["readers"], {"agree": 4, "differ": 0, "no_word": 0})
        new = self.bar(self.reviewed({"P1/s1/b1": e}, onsets=True))
        self.assertEqual(new["readers"], {"agree": 0, "differ": 4, "no_word": 0})
        out = os.path.join(self.tmp.name, "out")
        self.assertTrue(support.onsets(out))
        os.remove(os.path.join(out, "reader.json"))
        self.assertFalse(support.onsets(out))

    def test_the_risk_is_the_same_with_and_without_the_votes(self):
        e = entry()
        bare = {k: v for k, v in e.items() if k not in ("readers", "checks", "staff")}
        old, new = self.reviewed({"P1/s1/b1": bare}), self.reviewed({"P1/s1/b1": e})
        self.assertIsNotNone(self.bar(new)["risk"])
        self.assertEqual([(i["key"], i["risk"]) for i in old["items"]], [(i["key"], i["risk"]) for i in new["items"]])
        self.assertEqual(old["summary"].get("marked"), new["summary"].get("marked"))
        self.assertNotIn("suggestions", old["summary"])
        self.assertIn("reader.differs", [r["code"] for r in self.bar(old)["reasons"]])


del Assemble            # its tests run in test_assemble

if __name__ == "__main__":
    unittest.main()
