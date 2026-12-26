"""Unit tests for omrpipe/lywriter.py: repeat signs, and a file that holds several pieces."""
import os
import sys
import unittest
import xml.etree.ElementTree as ET

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from omrpipe import lywriter  # noqa: E402

FORWARD = '<barline location="left"><repeat direction="forward"/></barline>'
BACKWARD = '<barline location="right"><repeat direction="backward"/></barline>'
HEAD = ("<attributes><divisions>1</divisions><key><fifths>2</fifths></key><time><beats>3</beats>"
        "<beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>")
NEW_KEY = '<print new-system="yes"/><attributes><key><fifths>3</fifths></key></attributes>'


def n(step, dur=1):
    kind = {1: "quarter", 2: "half", 3: "half"}[dur]
    return (f"<note><pitch><step>{step}</step><octave>4</octave></pitch><duration>{dur}</duration>"
            f"<voice>1</voice><type>{kind}</type>{'<dot/>' if dur == 3 else ''}</note>")


def voice(measures, **options):
    """The lines of the one voice of a score with these measures."""
    xml = ('<score-partwise><part-list><score-part id="P1"><part-name>S</part-name></score-part>'
           '</part-list><part id="P1">'
           + "".join(f'<measure number="{i + 1}">{m}</measure>' for i, m in enumerate(measures))
           + "</part></score-partwise>")
    text, _notes = lywriter.build(ET.fromstring(xml), "T", [], german=False, **options)
    lines = text.split("\n")
    start = next(i for i, line in enumerate(lines) if line.startswith("PartOneVoiceOne"))
    return [line.strip() for line in lines[start + 1:lines.index("}", start)]]


class Repeats(unittest.TestCase):
    def test_a_repeat_starts_before_the_bar_that_carries_its_sign(self):
        got = voice([HEAD + n("D"), FORWARD + n("E", 3), n("G", 3) + BACKWARD, n("A", 2)])
        self.assertEqual(got, ["\\partial 4", "d4 |", '\\bar ".|:" e2. |', 'g2. \\bar ":|." |', "a2"])

    def test_a_sign_that_ends_one_repeat_and_starts_the_next_is_one_sign(self):
        got = voice([HEAD + FORWARD + n("E", 3), n("G", 3) + BACKWARD, FORWARD + n("A", 3) + BACKWARD,
                     n("B", 3)])
        self.assertEqual(got, ['\\bar ".|:" e2. |', "g2. |", '\\bar ":..:" a2. \\bar ":|." |', "b2. |"])


class Pieces(unittest.TestCase):
    MEASURES = [HEAD + n("D"), FORWARD + n("E", 3), n("G", 2) + BACKWARD,
                NEW_KEY + n("C"), FORWARD + n("F", 3), n("A", 2) + BACKWARD]

    def test_a_piece_that_starts_inside_the_file_has_its_key_and_its_upbeat(self):
        got = voice(self.MEASURES, starts=[0, 3])
        self.assertEqual(got, ["\\partial 4", "d4 |", '\\bar ".|:" e2. |',
                               # short by the upbeat: no bar check, the next piece counts anew
                               'g2 \\bar ":|."',
                               "\\key a \\major \\partial 4 c,4 |", '\\bar ".|:" f2. |  % 5',
                               'a2 \\bar ":|."'])

    def test_a_full_bar_after_a_short_last_bar_counts_anew(self):
        """No upbeat to set the place in the bar: without a reset every barline of the piece is off."""
        got = voice([HEAD + n("D"), n("E", 3), n("G", 2), NEW_KEY + n("F", 3), n("A", 3)], starts=[0, 3])
        self.assertEqual(got[3:5], ["g2", "\\key a \\major \\set Timing.measurePosition = #ZERO-MOMENT f2. |"])
        # a piece that follows a full last bar needs nothing
        got = voice([HEAD + n("E", 3), n("G", 3), NEW_KEY + n("F", 3), n("A", 3)], starts=[0, 2])
        self.assertEqual(got[1:3], ["g2. |", "\\key a \\major f2. |"])

    def test_an_upbeat_of_several_note_values_is_a_partial_too(self):
        head = HEAD.replace("<divisions>1</divisions>", "<divisions>2</divisions>")
        long = lambda step, dur: (f"<note><pitch><step>{step}</step><octave>4</octave></pitch>"
                                  f"<duration>{dur}</duration><voice>1</voice></note>")
        got = voice([head + long("E", 6), NEW_KEY + long("F", 5), long("A", 6)], starts=[0, 1])
        self.assertTrue(got[1].startswith("\\key a \\major \\partial 8*5 "), got[1])

    def test_as_one_piece_the_key_changes_and_the_short_bars_are_checked(self):
        got = voice(self.MEASURES)
        self.assertEqual(got[3:5], ['g2 \\bar ":|." |', "\\key a \\major c,4 |"])


if __name__ == "__main__":
    unittest.main()
