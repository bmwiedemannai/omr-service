"""The shape signs of the risk model (R6b): octave jumps, long notes short by a dot or by
half their value, ties read as slurs, spellings against the key."""
import os
import sys
import tempfile
import unittest
from fractions import Fraction

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from omrpipe import musicxml, risk  # noqa: E402


def n(bar, dur, midi=60, onset=0, staff=1, voice="1", chord=False):
    return musicxml.Note(0, staff, voice, bar, Fraction(onset), midi, Fraction(dur), chord=chord)


def score(notes, bars, time="4/4", extra=()):
    return musicxml.Score(notes, [musicxml.Attr(0, 0, "time", 0, time)] + list(extra), [bars], [1], [[]], ["V"])


def melody(bars, midis, dur=1):
    """One note per beat: bars x len(midis[bar]) quarter notes."""
    out = []
    for b in range(bars):
        for i, m in enumerate(midis[b]):
            out.append(n(b, dur, m, onset=i * dur))
    return out


XML = """<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="3.1"><part-list><score-part id="P1"><part-name>S</part-name></score-part></part-list>
<part id="P1">
<measure number="1"><attributes><divisions>1</divisions><key><fifths>4</fifths></key>
<time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
<note><pitch><step>E</step><octave>4</octave></pitch><duration>2</duration><voice>1</voice></note>
<note><pitch><step>A</step><alter>-1</alter><octave>4</octave></pitch><duration>1</duration><voice>1</voice></note>
<note><pitch><step>B</step><octave>4</octave></pitch><duration>1</duration><voice>1</voice>
<notations><slur type="start" number="1"/></notations></note>
</measure>
<measure number="2">
<note><pitch><step>B</step><octave>4</octave></pitch><duration>2</duration><voice>1</voice>
<notations><slur type="stop" number="1"/></notations></note>
<note><pitch><step>G</step><alter>1</alter><octave>4</octave></pitch><duration>2</duration><voice>1</voice>
<notations><fermata/></notations></note>
</measure>
<measure number="3">
<note><pitch><step>E</step><octave>4</octave></pitch><duration>2</duration><voice>1</voice>
<notations><fermata/></notations></note>
</measure>
</part></score-partwise>
"""


class Pitch(unittest.TestCase):
    def test_a_bar_an_octave_above_both_neighbours_without_a_leap_into_it(self):
        mids = [[60, 62, 64, 65], [72, 74, 76, 77], [64, 62, 60, 62]]
        self.assertEqual(risk.shape_signs(score(melody(3, mids), 3)).get((0, 1)), {"pitch.octave_jump": 1.0})

    def test_a_leap_that_stays_up_is_no_jump(self):
        mids = [[60, 62, 64, 65], [72, 74, 76, 77], [76, 74, 72, 74]]
        self.assertNotIn("pitch.octave_jump", risk.shape_signs(score(melody(3, mids), 3)).get((0, 1), {}))

    def test_a_bar_far_from_the_staffs_median(self):
        mids = [[60, 62, 64, 65]] * 6 + [[84, 86, 84, 86]] + [[60, 62, 64, 65]]
        got = risk.shape_signs(score(melody(8, mids), 8))
        self.assertEqual({k for k, v in got.items() if "pitch.range" in v}, {(0, 6)})


class Fill(unittest.TestCase):
    def test_a_dotted_whole_read_as_whole_in_three_two(self):
        notes = [n(0, 6), n(1, 4), n(2, 2), n(2, 2, onset=2), n(2, 2, onset=4), n(3, 6)]
        got = risk.shape_signs(score(notes, 4, "3/2"))
        self.assertEqual(got, {(0, 1): {"fill.long_short": 1.0}})

    def test_a_breve_read_as_whole_in_the_last_bar(self):
        notes = [n(0, 8), n(1, 8), n(2, 4)]
        self.assertEqual(risk.shape_signs(score(notes, 3, "4/2")), {(0, 2): {"fill.long_short": 1.0}})

    def test_the_complement_of_an_upbeat_and_a_first_bar_are_left_alone(self):
        notes = [n(0, 2), n(1, 4), n(1, 4, onset=4), n(2, 6)]      # upbeat of a half in 4/2
        self.assertEqual(risk.shape_signs(score(notes, 3, "4/2")), {})

    def test_the_upbeat_and_last_bar_of_every_piece_are_left_alone(self):
        # two pieces of three bars in 3/2, each with an upbeat of a half and a last bar of a
        # whole. Read as one piece, the whole in the middle looks like a dotted whole misread.
        notes = [n(b + k, d) for b in (0, 3) for k, d in ((0, 2), (1, 6), (2, 4))]
        self.assertEqual(risk.shape_signs(score(notes, 6, "3/2"), starts=[0, 3]), {})
        self.assertEqual(risk.shape_signs(score(notes, 6, "3/2")), {(0, 2): {"fill.long_short": 1.0}})

    def test_a_first_bar_of_rests_is_no_upbeat(self):
        notes = [n(0, 4, midi=None), n(1, 8), n(2, 4)]
        self.assertEqual(risk.shape_signs(score(notes, 3, "4/2")), {(0, 2): {"fill.long_short": 1.0}})

    def test_short_by_something_else_is_left_to_bar_fill(self):
        notes = [n(0, 4), n(1, 1), n(1, 1, onset=1), n(1, 1, onset=2), n(2, 4)]
        self.assertEqual(risk.shape_signs(score(notes, 3)), {})


class FromTheFile(unittest.TestCase):
    def setUp(self):
        fd, self.path = tempfile.mkstemp(suffix=".musicxml")
        with os.fdopen(fd, "w") as f:
            f.write(XML)

    def tearDown(self):
        os.unlink(self.path)

    def test_notations_keep_spelling_slurs_and_fermatas(self):
        marks = risk.notations(self.path)
        self.assertEqual([(x["step"], x["alter"]) for x in marks[(0, 0)]], [("E", 0), ("A", -1), ("B", 0)])
        self.assertTrue(marks[(0, 0)][2]["slur_start"] and marks[(0, 1)][0]["slur_stop"])
        self.assertTrue(marks[(0, 1)][1]["fermata"])

    def test_slur_on_one_pitch_spelling_against_the_key_short_bar_with_a_fermata(self):
        sc = musicxml.read(self.path)
        got = risk.shape_signs(sc, risk.notations(self.path))
        self.assertEqual(got[(0, 0)], {"tie.slur_same": 1.0, "spell.enharmonic": 1.0})   # A flat in E major
        self.assertNotIn((0, 1), got)                                                     # G sharp is in the key
        self.assertEqual(got[(0, 2)], {"fill.long_short": 1.0, "fill.fermata_short": 1.0})

    def test_without_the_notations_only_the_score_signs(self):
        got = risk.shape_signs(musicxml.read(self.path))
        self.assertEqual(got, {(0, 2): {"fill.long_short": 1.0}})

    def test_enharmonic_rule(self):
        self.assertTrue(risk.enharmonic_odd("A", -1, 4))      # A flat in E major (G sharp)
        self.assertFalse(risk.enharmonic_odd("F", 1, 0))      # F sharp in C: a chromatic note
        self.assertFalse(risk.enharmonic_odd("B", -1, 0))     # B flat in C
        self.assertFalse(risk.enharmonic_odd("G", 1, 0))      # G sharp in A minor
        self.assertTrue(risk.enharmonic_odd("D", 1, -3))      # D sharp in E flat major (E flat)


class InTheFeatures(unittest.TestCase):
    def test_the_row_carries_them_and_a_model_without_weights_ignores_them(self):
        notes = [n(1, 4)]
        f0 = risk.features(notes, [], False, {})
        f1 = risk.features(notes, [], False, {"shape": {"fill.long_short": 1.0}})
        self.assertEqual(f1, dict(f0, **{"fill.long_short": 1.0}))
        model = {"weights": {"bar.fill": 0.6}}
        self.assertEqual(risk.logit(f0, model), risk.logit(f1, model))
        self.assertEqual(risk.features(notes, [], False, {"shape": None}), f0)


if __name__ == "__main__":
    unittest.main()
