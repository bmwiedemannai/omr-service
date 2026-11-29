"""Unit tests for putting lyric words onto notes (no text reader needed)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from omrpipe import lyrics  # noqa: E402

WORDS = {"die", "mir", "sie", "ist", "mein", "leben", "gut", "und", "geld", "von", "hat", "recht",
         "als", "ein", "fleisch", "auf", "uns", "zu", "wir", "sind", "bei", "gleich", "wetter"}


def word(text, x0, x1, gaps=(), height=40):
    return {"text": text, "x0": x0, "x1": x1, "conf": 90, "gaps": [list(g) for g in gaps],
            "height": height}


class Syllables(unittest.TestCase):
    def test_one_syllable_per_group_of_vowels(self):
        for text, want in (("gleich", ["gleich"]), ("Leben", ["Le", "ben"]),
                           ("Palmenbaum", ["Pal", "men", "baum"]), ("machen", ["ma", "chen"]),
                           ("zwischen", ["zwi", "schen"]), ("Wetter", ["Wet", "ter"]),
                           ("Qualen", ["Qua", "len"]), ("Reichtum,", ["Reich", "tum,"]),
                           ("feindliches", ["feind", "li", "ches"])):
            self.assertEqual(lyrics.syllables(text), want)

    def test_hyphens_punctuation_and_specks_part_the_words_of_a_line(self):
        pieces, open_after = lyrics.fragments([word("von’Tha-rau", 0, 110), word("Leben,mein", 200, 300),
                                               word("-", 310, 315), word("ein-", 400, 440)])
        self.assertEqual([(p["text"], p["joined"]) for p in pieces],
                         [("von", False), ("Tha", False), ("rau", True), ("Leben,", False),
                          ("mein", False), ("ein", True)])
        self.assertTrue(open_after)


class WordSpaces(unittest.TestCase):
    def part(self, text, gaps, letter_gap=3.0, width=None):
        f = word(text, 0, width or 30 * len(text), gaps)
        f["letter_gap"] = letter_gap
        return lyrics.part_words(f, WORDS)

    def test_a_wide_gap_is_a_word_space(self):
        # "diemir": letters 30 px wide, a gap of 11 px after "die"
        self.assertEqual(self.part("diemir", [(45, 4), (92, 11), (140, 3)]), [3])

    def test_a_gap_one_letter_off_moves_to_where_words_are(self):
        self.assertEqual(self.part("sieistmein", [(118, 12), (215, 8)]), [3, 6])

    def test_letter_gaps_do_not_part_a_word(self):
        self.assertEqual(self.part("Leben", [(30, 4), (60, 4), (90, 5), (120, 3)]), [])
        self.assertEqual(self.part("mein", [(30, 6), (60, 3), (90, 2)]), [])

    def test_a_boundary_needs_a_vowel_on_both_sides(self):
        self.assertEqual(self.part("Blut", [(60, 9)]), [])           # "Bl ut" is no parting
        self.assertEqual(self.part("See", [(60, 15)]), [])           # nor between two vowels

    def test_a_capital_after_a_small_letter_starts_a_word(self):
        self.assertEqual(self.part("meinFleisch", []), [4])


class Placement(unittest.TestCase):
    def test_as_many_syllables_as_notes_go_one_to_one(self):
        line = [word("Leben", 0, 100), word("und", 150, 200), word("Tha-rau", 300, 420)]
        placed, problems, _ = lyrics.place_line(line, [10, 60, 170, 320, 400], WORDS)
        self.assertEqual([(s["note"], s["text"], s["syllabic"]) for s in placed],
                         [(0, "Le", "begin"), (1, "ben", "end"), (2, "und", "single"),
                          (3, "Tha", "begin"), (4, "rau", "end")])
        self.assertEqual(problems, [])

    def test_a_note_without_a_syllable_is_reported_and_skipped_by_place(self):
        line = [word("Gut", 0, 60), word("und", 300, 360)]
        placed, problems, _ = lyrics.place_line(line, [30, 150, 330], WORDS)
        self.assertEqual([(s["note"], s["text"]) for s in placed], [(0, "Gut"), (2, "und")])
        self.assertEqual(problems, ["1 of 3 notes have no syllable (2 syllables)"])

    def test_more_syllables_than_notes_share_a_note_and_are_reported(self):
        line = [word("Gut", 0, 60), word("und", 70, 130), word("Geld", 300, 380)]
        placed, problems, _ = lyrics.place_line(line, [50, 340], WORDS)
        self.assertEqual([(s["note"], s["text"]) for s in placed], [(0, "Gut und"), (1, "Geld")])
        self.assertIn("share a note", problems[0])

    def test_a_word_goes_on_over_the_end_of_a_line(self):
        _, _, open_after = lyrics.place_line([word("bei", 0, 50), word("ein-", 100, 160)], [20, 130], WORDS)
        self.assertTrue(open_after)
        placed, _, _ = lyrics.place_line([word("an-der", 0, 120)], [20, 90], WORDS, open_before=True)
        self.assertEqual([s["syllabic"] for s in placed], ["middle", "end"])


if __name__ == "__main__":
    unittest.main()
