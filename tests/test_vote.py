"""The second reader's bars laid beside the carrier's (omrpipe/vote.py)."""
import os
import sys
import unittest
from fractions import Fraction as F

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from omrpipe import vote  # noqa: E402

A = ((F(0), 60, F(1)), (F(1), 62, F(1)))
B = ((F(0), 64, F(2)),)
C = ((F(0), 65, F(1)), (F(1), 67, F(1)))


def carrier(*systems):
    """systems: lists of parts, a part being its bars (each one staff): bar numbers
    count on through the systems."""
    out, number = [], 1
    for k, parts in enumerate(systems):
        block = []
        for p, bars in enumerate(parts, 1):
            block.append((p, 1, [(number + i, [key]) for i, key in enumerate(bars)]))
        number += len(parts[0])
        out.append((k, block))
    return out


class Compare(unittest.TestCase):
    def test_bars_are_laid_side_by_side_by_system_staff_and_place(self):
        found, notes, disputed = vote.compare_page(carrier([[A, B], [C, C]], [[B], [A]]),
                                                   [[[A, B], [C, A]], [[B], [A]]])
        self.assertEqual({k: v[0] for k, v in found.items()},
                         {(1, 1): True, (1, 2): True, (2, 1): True, (2, 2): False, (1, 3): True, (2, 3): True})
        self.assertEqual(found[(2, 2)][1], "0:C4/1 1:D4/1")
        self.assertEqual((notes, disputed), ([], {}))

    def test_voices_do_not_matter_only_the_notes(self):
        mixed = tuple(sorted(A + B))
        # in whatever order (voice by voice, or by time) a reader lists the notes of a bar
        found, _, _ = vote.compare_page(carrier([[A + B]]), [[[mixed]]])
        self.assertEqual(found, {(1, 1): (True, "0:C4/1 0:E4/2 1:D4/1")})

    def test_a_system_with_another_number_of_staffs_is_disputed_not_compared(self):
        found, notes, disputed = vote.compare_page(carrier([[A, B]], [[C], [C]]),
                                                   [[[A, B], [C, C]], [[C], [C]]])
        self.assertEqual(sorted(found), [(1, 3), (2, 3)])
        self.assertEqual(disputed, {0: (2, 1)})
        self.assertIn("system 1: 2 staffs where the first reader has 1", notes[0])

    def test_another_number_of_systems_compares_nothing(self):
        found, notes, disputed = vote.compare_page(carrier([[A]], [[B]]), [[[A, B]]])
        self.assertEqual((found, disputed), ({}, {}))
        self.assertIn("1 systems where the first reader has 2", notes[0])

    def test_a_staff_with_another_number_of_bars_is_aligned_by_its_notes(self):
        found, notes, _ = vote.compare_page(carrier([[A, B, C]]), [[[A, C]]])
        self.assertEqual({k: v[0] for k, v in found.items()}, {(1, 1): True, (1, 3): True})
        self.assertIn("2 bars where the first reader has 3", notes[0])


class Gate(unittest.TestCase):
    def test_a_part_counts_from_four_bars_in_five(self):
        results = {(1, b): (b != 3, "") for b in range(1, 6)}
        results.update({(2, b): (b > 2, "") for b in range(1, 6)})
        share, out = vote.gate(results, [1, 2, 3])
        self.assertEqual(share, {1: F(4, 5), 2: F(3, 5)})
        self.assertEqual(out, {2})


if __name__ == "__main__":
    unittest.main()
