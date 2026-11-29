"""Unit tests for the readers and the comparison the bench relies on."""
import os
import sys
import tempfile
import unittest
from collections import Counter
from fractions import Fraction as F

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from omrpipe import compare, lytruth, musicxml, shape  # noqa: E402

LY = r"""
\include "deutsch.ly"
global = { \key b \major \time 3/4 }
Sop = \relative c' {
  f4.\f g8 f4 f b b c4. d8 c4 b2 \oneVoice r4 \voiceOne
  \bar "|."
}
Alt = \relative c' {
  \override Voice.NoteHead.color = "#770000"
  d4. es8 d4 d d d es4. f8 es4 d2 s4
}
Bas = \relative c {
  b4. b8 b4 b b b f'4. f8 f4 b,2~ b4
}
"""


def note(step, octave, dur, voice, staff=1, alter=None, chord=False, rest=False, pos=None,
         tie=None):
    """One <note>, written the way homr does (voice after type, alter after octave)."""
    body = "<chord/>" if chord else ""
    if rest:
        body += "<rest/>"
    else:
        body += f"<pitch><step>{step}</step><octave>{octave}</octave>"
        body += f"<alter>{alter}</alter></pitch>" if alter is not None else "</pitch>"
    body += f"<duration>{dur}</duration><type>quarter</type><voice>{voice}</voice>"
    body += f"<staff>{staff}</staff>"
    if tie:
        body += f'<tie type="{tie}"/>'
    if pos:
        body += f"<!-- imgpos: {pos[0]}, {pos[1]} -->"
    return f"<note>{body}</note>"


def score(measures, staves=1):
    head = (f"<attributes><divisions>2</divisions><staves>{staves}</staves></attributes>"
            '<attributes><clef number="1"><sign>G</sign><line>2</line></clef>'
            "<key><fifths>-2</fifths></key><time><beats>3</beats><beat-type>4</beat-type></time>"
            "</attributes>")
    out = []
    for i, m in enumerate(measures):
        out.append(f'<measure number="{i + 1}">{head if i == 0 else ""}{m}</measure>')
    return ('<?xml version="1.0"?><score-partwise><part-list><score-part id="P1">'
            "<part-name>Piano</part-name></score-part></part-list>"
            f'<part id="P1">{"".join(out)}</part></score-partwise>')


class Files(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def write(self, name, text):
        path = os.path.join(self.tmp.name, name)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        return path


class LyTruth(Files):
    def test_german_names_relative_octaves_and_durations(self):
        v, bar = lytruth.voices(self.write("a.ly", LY))
        self.assertEqual(bar, F(3))
        self.assertEqual(sorted(v), ["Alt", "Bas", "Sop"])
        sop = v["Sop"]
        # f' g' f' | f' b' (B flat 4) b' | c'' d'' c'' | b'2 r4
        self.assertEqual([e[1] for e in sop], [65, 67, 65, 65, 70, 70, 72, 74, 72, 70, None])
        self.assertEqual([e[2] for e in sop[:3]], [F(3, 2), F(1, 2), F(1)])
        self.assertEqual(sop[-1][0], F(11))               # the rest starts on beat 3 of bar 4
        self.assertEqual(v["Alt"][1][1], 63)                # es' = E flat 4
        self.assertEqual(v["Alt"][-1][1], "skip")           # s4 is a spacer, not a rest
        bas = v["Bas"]
        self.assertEqual([e[1] for e in bas[:7]], [46, 46, 46, 46, 46, 46, 53])   # b = B flat 2, f' up
        self.assertEqual(bas[-2][1:], (46, F(2), True))     # b,2~ is tied on

    def test_dutch_names_without_the_include(self):
        v, _ = lytruth.voices(self.write("d.ly", "\\time 4/4\nX = \\relative c' { bes4 b es fis }\n"))
        self.assertEqual([e[1] for e in v["X"]], [58, 59, 63, 66])

    def test_key(self):
        self.assertEqual(lytruth.key_fifths(self.write("k.ly", LY)), -2)

    def test_unreadable_input_is_an_error_not_a_guess(self):
        with self.assertRaises(ValueError):
            lytruth.voices(self.write("c.ly", "\\time 4/4\nX = \\relative c' { <c e>4 }\n"))


class MusicXml(Files):
    def test_voices_backup_chords_positions_and_alter_after_octave(self):
        m1 = (note("F", 4, 2, 1, pos=(100, 50)) + "<backup><duration>2</duration></backup>"
              + note("D", 4, 2, 2) + note("B", 4, 2, 1, alter=-1) + note("D", 5, 2, 1, chord=True)
              + note("C", 4, 2, 1, rest=True))
        s = musicxml.read(self.write("a.musicxml", score([m1])))
        self.assertEqual(s.bars, [1])
        got = [(n.voice, n.onset, n.midi, n.chord) for n in s.notes]
        self.assertEqual(got, [("1", F(0), 65, False), ("2", F(0), 62, False),
                               ("1", F(1), 70, False), ("1", F(1), 74, True),
                               ("1", F(2), None, False)])
        self.assertEqual(s.notes[0].pos, (100, 50))
        self.assertIsNone(s.notes[1].pos)
        kinds = {(a.kind, a.value) for a in s.attrs}
        self.assertEqual(kinds, {("clef", "G2"), ("key", "-2"), ("time", "3/4")})
        self.assertEqual(s.names, ["Piano"])

    def test_tie_continuations_are_not_sounding_notes(self):
        m = note("C", 4, 2, 1, tie="start") + note("C", 4, 2, 1, tie="stop") + note("D", 4, 2, 1)
        s = musicxml.read(self.write("t.musicxml", score([m])))
        self.assertEqual([n.midi for n in musicxml.sounding(s.notes)], [60, 62])


class Shape(Files):
    def lines(self, measure):
        s = musicxml.read(self.write("s.musicxml", score([measure])))
        up, lo, extra = shape.two_lines(s.notes)
        return [(e.onset, e.midi, e.shared) for e in up], [(e.onset, e.midi, e.shared) for e in lo], extra

    def test_two_voices_stay_apart(self):
        up, lo, extra = self.lines(note("A", 4, 2, 1) + "<backup><duration>2</duration></backup>"
                                   + note("F", 4, 2, 2))
        self.assertEqual((up, lo, extra), ([(F(0), 69, False)], [(F(0), 65, False)], 0))

    def test_a_note_only_one_voice_has_belongs_to_both(self):
        # beat 1: both voices; beat 2: one notehead with two stems, written for voice 1 only
        m = (note("C", 4, 2, 1) + "<backup><duration>2</duration></backup>" + note("A", 3, 2, 2)
             + note("C", 4, 2, 1))
        up, lo, _ = self.lines(m)
        self.assertEqual(up, [(F(0), 60, False), (F(1), 60, False)])
        self.assertEqual(lo, [(F(0), 57, False), (F(1), 60, True)])

    def test_a_longer_note_in_the_other_voice_is_not_a_gap(self):
        # voice 1: two quarters; voice 2: one half note under both
        m = (note("E", 4, 2, 1) + note("F", 4, 2, 1) + "<backup><duration>4</duration></backup>"
             + note("C", 4, 4, 2))
        up, lo, _ = self.lines(m)
        self.assertEqual(lo, [(F(0), 60, False)])
        self.assertEqual(len(up), 2)

    def test_one_voice_with_chords_gives_top_and_bottom(self):
        up, lo, _ = self.lines(note("C", 4, 2, 1) + note("E", 4, 2, 1, chord=True))
        self.assertEqual((up[0][1], lo[0][1]), (64, 60))


class Compare(Files):
    def test_alignment_survives_a_missing_bar(self):
        bars = [Counter({(F(0), 60 + i): 1}) for i in range(5)]
        got = compare.align_bars(bars, bars[:2] + bars[3:])
        self.assertEqual(got, {0: 0, 1: 1, 2: 3, 3: 4})

    def test_a_perfect_reading_and_one_with_a_phantom_note(self):
        ly = self.write("t.ly", "\\time 3/4\nUp = \\relative c'' { a4 a a }\nLo = \\relative c' { f4 f f }\n")
        good = (note("A", 4, 2, 1) + "<backup><duration>2</duration></backup>" + note("F", 4, 2, 2)
                + note("A", 4, 2, 1) + "<backup><duration>2</duration></backup>" + note("F", 4, 2, 2)
                + note("A", 4, 2, 1) + "<backup><duration>2</duration></backup>" + note("F", 4, 2, 2))
        r = compare.compare(ly, [["Up", "Lo"]], self.write("g.musicxml", score([good])))
        self.assertEqual((r["right"], r["noteheads_truth"], r["noteheads_read"]), (6, 6, 6))
        self.assertEqual((r["line_notes_right"], r["line_notes_truth"]), (6, 6))
        self.assertEqual(r["differences"], [])
        bad = good.replace("<step>F</step>", "<step>G</step>", 1)
        r = compare.compare(ly, [["Up", "Lo"]], self.write("b.musicxml", score([bad])))
        self.assertEqual((r["right"], r["noteheads_read"]), (5, 6))
        self.assertEqual(r["differences"],
                         [{"staff": 1, "bar": 1, "missing": ["0:F4/1"], "extra": ["0:G4/1"]}])
        self.assertEqual([x["bars_differing"] for x in r["lines"]], [[], [1]])


if __name__ == "__main__":
    unittest.main()
