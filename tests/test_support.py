"""Unit tests for omrpipe/support.py: the readers' word in the review list."""
import json
import os
import sys
import unittest
from fractions import Fraction as F

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from types import SimpleNamespace  # noqa: E402

from omrpipe import fix, musicxml, review, support  # noqa: E402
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

    def test_the_reasons_of_the_newer_vote_rules_are_named(self):
        """+fill (homr's bar is short, a reader has a full one) and the two refusals for a line
        without a trusted clef, where every reader may have homr's notes."""
        same = dict(m9=HOMR, v4=HOMR, head=HOMR, graph=HOMR)
        short = support.reasons([entry(v4=HOMR, head=HOMR, graph=HOMR, why="homr_fill:m9")])
        self.assertEqual([r["code"] for r in short], ["reader.differs", "reader.short"])
        self.assertIn("map reader reads a full bar", short[1]["detail"])
        self.assertIn("map reader and map reader v4 read a full bar",
                      support.reasons([entry(head=HOMR, graph=HOMR, why="homr_fill:m9,v4")])[1]["detail"])
        self.assertEqual(self.codes(entry(**same, why="dots2:missed")), ["reader.dots"])
        self.assertEqual(self.codes(entry(**same, why="breve:strokes")), ["reader.breve"])
        for why in ("clefin:missed", "clefin:last", "clefin:only_homr"):
            self.assertEqual(self.codes(entry(**same, why=why)), ["reader.clef_inside"])
        unknown = support.reasons([entry(**same, why="new_rule:x")])      # a rule this service does not know
        self.assertEqual([r["code"] for r in unknown], ["reader.check"])
        self.assertIn("new_rule:x", unknown[0]["detail"])
        self.assertEqual(self.codes(entry(**same, why=support.NO_START)), ["reader.no_clef"])
        self.assertEqual(self.codes(entry(**same, why=support.DOUBT_START)), ["reader.clef_doubt"])

    def test_a_reader_without_a_word_says_why(self):
        e = entry(m9=HOMR, v4=HOMR)
        for why, text in (("fill", "does not fill the bar"), ("stemless", "without a stem"),
                          ("voices_stem", "two voices"), ("hollow_beamed", "under a beam"),
                          ("clef_change", "clef inside a line")):
            e["readers"]["graph"] = {"reading": "n", "homr": None, "open": why}
            self.assertIn(text, support.silent(e)["graph"])

    def test_the_detail_names_the_readers_and_their_notes(self):
        detail = support.reasons([entry(v4=HOMR)])[0]["detail"]
        self.assertIn("1 of 4 readers", detail)
        self.assertIn("map reader, head reader and graph reader: 0:A4/1 1:C5/1", detail)


class NoWord(unittest.TestCase):
    def test_a_reader_without_a_word_is_named_with_its_reason(self):
        e = entry(v4=HOMR)
        e["readers"]["head"]["open"] = "unplaced"
        e["readers"]["graph"]["open"] = "low_conf"
        self.assertEqual(support.silent(e), {
            "head": "its bars of this staff could not be laid on the bars of the reading",
            "graph": "it was not sure of its own reading"})
        reason = support.reasons([e])[0]
        self.assertEqual(reason["code"], "reader.differs")
        self.assertTrue(reason["detail"].endswith(
            "no word from head reader (its bars of this staff could not be laid on the bars of the "
            "reading); graph reader (it was not sure of its own reading)"), reason["detail"])

    def test_a_reader_that_has_no_bar_or_could_not_tell_the_voices(self):
        e = entry(v4=None, opened=("head",))
        self.assertEqual(support.silent(e), {"v4": "it found no bar here",
                                             "head": "it could not tell the two voices apart"})


class Names(unittest.TestCase):
    def test_the_readers_notes_are_named_by_the_key_they_read(self):
        self.assertEqual(support.show("0:68/1 1:66/1", 3), "0:G#4/1 1:F#4/1")
        self.assertEqual(support.show("0:68/1", -4), "0:Ab4/1")
        self.assertEqual(support.show("0:68/1", 3, {68: "Ab4"}), "0:Ab4/1")      # as the reading spells it
        e = dict(entry("0:68/1", "0:68/1", "0:68/1", "0:68/1"), ctx="treble/3")
        self.assertIn("0:G#4/1", support.reasons([e])[0]["detail"])


class Upbeat(unittest.TestCase):
    def test_an_upbeat_that_does_not_fill_the_metre_is_not_held_against_the_readers(self):
        same = dict(m9=HOMR, v4=HOMR, head=HOMR, graph=HOMR)
        e = support.upbeat(entry(**same, why="fill_bad"))
        self.assertEqual((e["agrees"], e["upbeat"], "why" in e), (True, True, False))
        self.assertEqual(support.reasons([e]), [])
        ledger = entry(**same, why="ledger")
        self.assertIs(support.upbeat(ledger), ledger)


class DoubleDot(unittest.TestCase):
    """The reading's own bar with a second dot (reader_job --repair ddot)."""
    READ = [(F(0), 69, F(1)), (F(1), 69, F(3, 4)), (F(7, 4), 66, F(1, 8))]
    WORD = "0:69/1 1:69/0.75 1.75:66/0.125"

    def bar(self, notes=(("0", "1"), ("1", "7/8"), ("15/8", "1/8")), holes=(("1", "3/4"),), agrees=False, **more):
        rep = {"kind": "ddot", "holes": holes, "notes": notes, "readers": {"m9": 0, "graph": 1}, "conf": 0.8,
               "refused": None, **more}
        e = entry(*[self.WORD] * 4, agrees=agrees, why="ddot:hole")
        for op in e["readers"].values():
            op["homr"] = True
        return dict(e, repair=rep)

    def offer(self, e, notes=READ, **more):
        return support.suggestion([e], notes, {66: "F#4", 69: "A4"}, **more)

    def test_the_gap_is_filled_and_the_tie_kept(self):
        self.assertEqual(self.offer(self.bar(), tied={(F(0), 69)}),
                         {"kind": "ddot", "fix": "A4/1~ A4/7/8 F#4/1/8", "readers": ["graph reader"], "conf": 0.8,
                          "voices_guessed": False})

    def test_two_gaps_and_a_rest_at_the_end(self):
        e = self.bar((("0", "7/8"), ("7/8", "1/8"), ("1", "7/8"), ("15/8", "1/8"), ("2", "1")),
                     (("0", "3/4"), ("7/8", "3/4")))
        read = [(F(0), 69, F(3, 4)), (F(3, 4), 66, F(1, 8)), (F(7, 8), 69, F(3, 4)), (F(13, 8), 66, F(1, 8))]
        self.assertEqual(self.offer(e, read)["fix"], "A4/7/8 F#4/1/8 A4/7/8 F#4/1/8 r/1")

    def test_a_double_dotted_rest(self):
        self.assertEqual(self.offer(self.bar(), [(F(7, 4), 66, F(1, 8))])["fix"], "r/15/8 F#4/1/8")

    def test_nothing_is_offered(self):
        self.assertIsNone(self.offer(self.bar(refused="no reader sees two dots")))
        self.assertIsNone(self.offer(self.bar(agrees=True)))
        self.assertIsNone(self.offer({k: v for k, v in self.bar().items() if k != "repair"}))
        fixed = [(F(0), 69, F(1)), (F(1), 69, F(7, 8)), (F(15, 8), 66, F(1, 8))]
        self.assertIsNone(self.offer(self.bar(), fixed))                       # corrected since

    def test_the_reason(self):
        self.assertEqual([r["code"] for r in support.reasons([self.bar()])], ["reader.double_dot"])


class Rings(unittest.TestCase):
    """Where the notes of a suggestion would stand on the page."""
    NOTES = [musicxml.Note(0, 1, "1", 0, F(0), 69, F(1), pos=(100, 62)),
             musicxml.Note(0, 1, "1", 0, F(1), 71, F(1), pos=(200, 57))]
    LINES = staticmethod(lambda x: (40.0, 80.0))          # the top and the bottom line: E4 lies at 80

    def test_the_bottom_line_of_a_clef(self):
        # as 7 * octave + step: E4, G2, E3 (the 8 below the clef), F3, D3, C4
        got = {clef: review._bottom_line(clef) for clef in ("G2", "F4", "G2-8", "C3", "C4", "C1")}
        self.assertEqual(got, {"G2": 30, "F4": 18, "G2-8": 23, "C3": 24, "C4": 22, "C1": 28})
        self.assertIsNone(review._bottom_line("percussion"))
        self.assertIsNone(review._bottom_line(None))

    def test_a_note_the_reading_does_not_have_stands_at_its_time_on_its_line(self):
        # A4 on the first beat is the reading's own note; C5 instead of B4 on the second
        self.assertEqual(review._offer_heads("A4/1 C5/1", self.NOTES, "G2", self.LINES),
                         [{"x": 200, "y": 55, "name": "C5"}])
        # between two notes of the reading; a rest and a gap take their time
        self.assertEqual(review._offer_heads("r/1/2 G#4/1/2 B4/1 | s/1 E4/1", self.NOTES, "G2", self.LINES),
                         [{"x": 150, "y": 70, "name": "G#4"}, {"x": 200, "y": 80, "name": "E4"}])
        # in the bass clef the same staff lines carry other notes
        self.assertEqual(review._offer_heads("G2/1", self.NOTES, "F4", self.LINES),
                         [{"x": 100, "y": 80, "name": "G2"}])

    def test_nothing_is_said_where_the_place_is_not_known(self):
        self.assertEqual(review._offer_heads("C5/1", self.NOTES, "percussion", self.LINES), [])
        self.assertEqual(review._offer_heads("C5/1", self.NOTES, "G2", lambda x: None), [])
        bare = [n._replace(pos=None) for n in self.NOTES]
        self.assertEqual(review._offer_heads("C5/1", bare, "G2", self.LINES), [])
        self.assertEqual(review._offer_heads("C5", self.NOTES, "G2", self.LINES), [])     # no line of notes

    def test_the_lines_of_a_staff_at_a_place(self):
        # five lines that rise by 10 over 100 pixels
        lines = [[[0, 10 * k], [100, 10 * k + 10]] for k in range(5)]
        lay = SimpleNamespace(systems=[{"staffs": [{"lines": lines}]}])
        self.assertEqual(review._staff_at(lay, 0, 0, 50), (5.0, 45.0))
        self.assertEqual(review._staff_at(lay, 0, 0, -20), (0, 40))            # left of the lines: their start
        self.assertEqual(review._staff_at(lay, 0, 0, 500), (10, 50))
        self.assertIsNone(review._staff_at(lay, 0, 3, 50))
        self.assertIsNone(review._staff_at(None, 0, 0, 50))
        self.assertIsNone(review._staff_at(lay, None, None, 50))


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

    def test_a_second_dot_is_offered_and_marks_the_bar(self):
        # bar 2, lower staff: E4 E4, here with a gap that only the entry's "repair" fills
        same = "0:64/1 1:64/1"
        rep = {"kind": "ddot", "holes": [["0", "1"]], "notes": [["0", "7/6"], ["7/6", "1"]],
               "readers": {"m9": 1, "graph": 0}, "conf": 0.7, "refused": None}
        e = dict(entry(same, same, same, same, why="ddot:hole"), repair=rep)
        for op in e["readers"].values():
            op["homr"] = True
        item = self.bar(self.reviewed({"P2/s1/b2": e}, onsets=True), "P2", 2)
        self.assertEqual((item["suggestion"]["kind"], item["suggestion"]["readers"]), ("ddot", ["map reader"]))
        self.assertNotIn("heads", item["suggestion"])
        self.assertGreaterEqual(item["risk"], review.DISAGREE)
        plain = self.bar(self.reviewed({"P2/s1/b2": {k: v for k, v in e.items() if k != "repair"}}, onsets=True), "P2", 2)
        self.assertNotIn("suggestion", plain)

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

    def test_the_list_says_what_the_vote_came_to(self):
        # bar 1: the upper staff is confirmed, the lower one is not; nobody has a bar 2
        upper, lower = "0:65/1 0:69/1 1:67/1 1:71/1", "0:53/2 0:60/1 1:62/1"
        yes = entry(upper, upper, upper, upper, agrees=True)
        for op in yes["readers"].values():
            op["homr"] = True
        yes["confirm"] = True                     # v4's own word, as its "homr" says
        no = entry(lower, "0:53/2 0:60/2", "0:53/2 0:60/2", "0:53/2 0:60/2", why="need_2_of:x")
        no["readers"]["m9"]["homr"] = True
        data = self.reviewed({"P1/s1/b1": yes, "P2/s1/b1": no}, onsets=True)
        codes = lambda part, bar: [r["code"] for r in self.bar(data, part, bar)["reasons"]]
        self.assertEqual(codes("P1", 1), ["vote.readers_agree"])
        self.assertEqual(self.bar(data)["reasons"][0]["detail"], "4 of 4 further readers have the same notes")
        self.assertEqual(codes("P2", 1), ["reader.differs", "vote.readers_open"])
        self.assertEqual(self.bar(data, "P2")["reasons"][1]["detail"],
                         "1 of 4 further readers have the same notes; that did not confirm the bar")
        # the readers read this page and have no bar where the reading has its second one
        self.assertEqual(codes("P1", 2), ["reader.no_bar", "vote.readers_open", "asm.shared_notehead"])
        self.assertNotIn("vote.unverified", [c for i in data["items"] for c in [r["code"] for r in i["reasons"]]])
        self.assertEqual((data["summary"]["confirmed_by_readers"], data["summary"]["unverified"]), (1, 3))
        self.assertIn("the further readers confirm 1 part-bars", data["summary"]["sentence"])

    def test_beside_the_checker_the_vote_still_has_its_word(self):
        """A job with both the checker and the vote's readers: the bar is not "one reading"."""
        self.job([page([BAR1, BAR2])])
        out = os.path.join(self.tmp.name, "out")
        upper = "0:65/1 0:69/1 1:67/1 1:71/1"
        yes = entry(upper, upper, upper, upper, agrees=True)
        for op in yes["readers"].values():
            op["homr"] = True
        with open(os.path.join(out, "manifest.json"), encoding="utf-8") as f:
            ids = [b["id"] for p in json.load(f)["pages"] for b in p["bars"]]
        with open(os.path.join(out, "check.json"), "w", encoding="utf-8") as f:
            json.dump({"bars": {i: {"checked": True, "flags": [], "review": []} for i in ids}}, f)
        with open(os.path.join(out, "reader.json"), "w", encoding="utf-8") as f:
            json.dump({"version": 1, "pages": [], "bars": {"P1/s1/b1": yes}, "onsets": "manifest"}, f)
        review.review(self.tmp.name)
        with open(os.path.join(out, "review.json"), encoding="utf-8") as f:
            data = json.load(f)
        codes = [r["code"] for r in self.bar(data)["reasons"]]
        self.assertIn("vote.readers_agree", codes)
        self.assertNotIn("vote.single_reading", codes)
        self.assertEqual(data["summary"]["confirmed_by_readers"], 1)
        # the lower staff has no word of the vote's readers: there the checker's word stands alone
        self.assertNotIn("vote.single_reading", [r["code"] for r in self.bar(data, "P1", 2)["reasons"]])

    def test_a_line_without_a_trusted_clef_is_marked_whatever_the_readers_agree_on(self):
        upper = "0:65/1 0:69/1 1:67/1 1:71/1"
        for why, code, least in ((support.NO_START, "reader.no_clef", review.CLEF_RISK),
                                 (support.DOUBT_START, "reader.clef_doubt", review.CLEF_RISK),
                                 ("clefin:missed", "reader.clef_inside", review.CLEF_INSIDE_RISK)):
            e = entry(upper, upper, upper, upper, why=why)
            for op in e["readers"].values():
                op["homr"] = True
            item = self.bar(self.reviewed({"P1/s1/b1": e}, onsets=True))
            self.assertIn(code, [r["code"] for r in item["reasons"]])
            self.assertIn("vote.readers_open", [r["code"] for r in item["reasons"]])
            self.assertGreaterEqual(item["risk"], least)

    def test_a_line_without_a_trusted_clef_is_marked_where_no_reader_ran_too(self):
        """The mark is in the manifest (carry): a failed reader stage must not hide it."""
        for state, code in (("none", "reader.no_clef"), ("doubt", "reader.clef_doubt")):
            self.job([page([BAR1, BAR2])])
            path = os.path.join(self.tmp.name, "out", "manifest.json")
            with open(path, encoding="utf-8") as f:
                man = json.load(f)
            bars = [b for pg in man["pages"] + man.get("empty", []) for b in pg["bars"]]
            for b in bars:
                if b["id"].startswith("P1/") and b["id"].endswith("/b1"):
                    b["start"] = {"state": state, "clef": "G2", "key": None}
            self.assertEqual(support.starts(os.path.dirname(path)), {})   # as assembled: no mark
            with open(path, "w", encoding="utf-8") as f:
                json.dump(man, f)
            self.assertEqual(support.starts(os.path.dirname(path)), {(1, 1): state})
            review.review(self.tmp.name)
            with open(os.path.join(self.tmp.name, "out", "review.json"), encoding="utf-8") as f:
                data = json.load(f)
            item = self.bar(data)
            self.assertEqual([r["code"] for r in item["reasons"] if r["code"].startswith("reader.")], [code])
            self.assertGreaterEqual(item["risk"], review.CLEF_RISK)
            self.assertNotIn("reader.", " ".join(r["code"] for r in self.bar(data, "P1", 2)["reasons"]))

    def test_three_readers_with_the_reading_outweigh_the_doubt_of_one(self):
        """v4 alone differs (the sign the risk model knows): with three of four readers on the
        reading's side that does not mark the bar; with two, or an open vote, it counts as before."""
        upper = "0:65/1 0:69/1 1:67/1 1:71/1"

        def bar(with_reading, agrees=True, **more):
            e = entry(*[upper if name in with_reading else "0:60/2" for name in ("m9", "v4", "head", "graph")],
                      agrees=agrees, **more)
            for name, op in e["readers"].items():
                op["homr"] = name in with_reading
            e["confirm"] = "v4" in with_reading
            return self.bar(self.reviewed({"P1/s1/b1": e}, onsets=True))
        two = bar(("m9", "head"))
        self.assertGreater(two["risk"], review.VOTE_CAP)
        self.assertNotIn("vote.strong", [r["code"] for r in two["reasons"]])
        three = bar(("m9", "head", "graph"))
        self.assertEqual(three["risk"], review.VOTE_CAP)
        strong = [r for r in three["reasons"] if r["code"] == "vote.strong"]
        self.assertEqual([r["was"] for r in strong], [two["risk"]])
        self.assertIn("3 of 4", strong[0]["detail"])
        # a veto leaves the bar open: three readers with the same notes do not lift it
        vetoed = bar(("m9", "head", "graph"), agrees=False, why="tie")
        self.assertEqual(vetoed["risk"], two["risk"])
        self.assertNotIn("vote.strong", [r["code"] for r in vetoed["reasons"]])

    def strong(self, before_review):
        """Bar 1 of P1 with three of four readers on the reading's side, reviewed after
        before_review(out directory) changed the job's files."""
        upper = "0:65/1 0:69/1 1:67/1 1:71/1"
        e = entry(upper, "0:60/2", upper, upper, agrees=True)
        for name, op in e["readers"].items():
            op["homr"] = name != "v4"
        e["confirm"] = False
        self.job([page([BAR1, BAR2])])
        out = os.path.join(self.tmp.name, "out")
        with open(os.path.join(out, "reader.json"), "w", encoding="utf-8") as f:
            json.dump({"version": 1, "pages": [], "bars": {"P1/s1/b1": e}, "onsets": "manifest"}, f)
        before_review(out)
        review.review(self.tmp.name)
        with open(os.path.join(out, "review.json"), encoding="utf-8") as f:
            return self.bar(json.load(f))

    def test_the_strong_vote_alone_is_no_sign_of_doubt(self):
        item = self.strong(lambda out: None)
        self.assertEqual(item["risk"], review.VOTE_CAP)
        self.assertIn("vote.strong", review.QUIET)
        self.assertNotIn("crop", item)            # nothing but quiet reasons: no picture of the bar

    def test_a_line_without_a_trusted_clef_is_marked_whatever_three_readers_say(self):
        def doubt(out):
            path = os.path.join(out, "manifest.json")
            with open(path, encoding="utf-8") as f:
                man = json.load(f)
            for b in (b for pg in man["pages"] + man.get("empty", []) for b in pg["bars"]):
                if b["id"].startswith("P1/") and b["id"].endswith("/b1"):
                    b["start"] = {"state": "doubt", "clef": "G2", "key": None}
            with open(path, "w", encoding="utf-8") as f:
                json.dump(man, f)
        item = self.strong(doubt)
        self.assertEqual(item["risk"], review.CLEF_RISK)
        codes = [r["code"] for r in item["reasons"]]
        self.assertIn("reader.clef_doubt", codes)
        self.assertNotIn("vote.strong", codes)

    def test_variant_readings_that_differ_keep_their_weight(self):
        """Not counted on a truth set yet: the strong vote does not outweigh them."""
        def variants(words):
            def write(out):
                with open(os.path.join(out, "variants.json"), "w", encoding="utf-8") as f:
                    json.dump({"version": 1, "bars": {"P1/s1/b1": words}}, f)
                path = os.path.join(self.tmp.name, "job.json")      # the stage's own model
                with open(path, encoding="utf-8") as f:
                    job = json.load(f)
                with open(path, "w", encoding="utf-8") as f:
                    json.dump(dict(job, risk_model="variants"), f)
            return write
        agree = self.strong(variants({"homr": [4, 0], "reader": [2, 0]}))
        self.assertLessEqual(agree["risk"], review.VOTE_CAP)
        for words in ({"homr": [4, 0], "reader": [2, 2]}, {"homr": [4, 2], "reader": [2, 0]}):
            item = self.strong(variants(words))
            self.assertNotIn("vote.strong", [r["code"] for r in item["reasons"]])

    def test_without_the_vote_a_bar_is_unverified_as_before(self):
        self.job([page([BAR1, BAR2])])
        review.review(self.tmp.name)
        with open(os.path.join(self.tmp.name, "out", "review.json"), encoding="utf-8") as f:
            data = json.load(f)
        self.assertEqual({r["code"] for i in data["items"] if i["kind"] == "bar" for r in i["reasons"]
                          if r["code"].startswith(("vote.", "reader."))}, {"vote.unverified"})
        self.assertNotIn("confirmed_by_readers", data["summary"])

    def test_the_notes_that_were_read_have_their_places_for_the_rings(self):
        data = self.reviewed({})
        item = self.bar(data)
        # bar 1, upper staff: the reader gave a place for the first note of either voice
        self.assertEqual(item["heads"], [{"x": 10, "y": 10, "name": "A4", "voice": 1},
                                         {"x": 10, "y": 30, "name": "F4", "voice": 2}])
        self.assertEqual(item["ring"], 12)                    # no layout: a notehead of the usual size
        self.assertNotIn("heads", self.bar(data, "P1", 2))    # no places in bar 2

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
