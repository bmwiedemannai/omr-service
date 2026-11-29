"""Unit tests for the lyrics measure of bench/lyrics.py: the truth parser, the two
measures, and the parts of the baseline reader that need no Tesseract."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                "bench"))
import lyrics  # noqa: E402

LY = r"""
\include "deutsch.ly"
Sop = \relative c' { f4. g8 f4 f b b }
% Old = \lyricmode { \set stanza = "9." not a verse }
VerseA = \lyricmode {
\set stanza = "1."
Änn -- chen von Tha -- rau ist, die mir ge -- fällt,   % the comma stays
sie ist mein Le -- ben, mein Licht, mei -- ne Sonn'.
}
VerseB = \lyricmode {
\set stanza = "2."
Käm al -- les Wet -- ter __ gleich _ auf uns zu schlahn,
soll uns -- rer Lie -- be Ver -- kno  -- ti -- gung sein.
}
\score { \new Staff \Sop }
"""


class TruthVerses(unittest.TestCase):
    def test_blocks_become_verses_with_syllables_joined(self):
        self.assertEqual(lyrics.truth_verses(LY), {
            1: "Ännchen von Tharau ist, die mir gefällt, "
               "sie ist mein Leben, mein Licht, meine Sonn'.",
            2: "Käm alles Wetter gleich auf uns zu schlahn, soll unsrer Liebe Verknotigung sein."})

    def test_single_block_needs_no_stanza(self):
        self.assertEqual(lyrics.truth_verses(r"T = \lyricmode { Ky -- ri -- e }"), {1: "Kyrie"})

    def test_durations_skips_strings_and_two_words_on_one_note(self):
        text = r'''T = \lyricmode { \set stanza = "3. " \set ignoreMelismata = ##t
                   Glo4 -- ri8. -- a2 \skip 4 "in ex" -- cel -- sis De~o De_i }'''
        self.assertEqual(lyrics.truth_verses(text), {3: "Gloria in excelsis De o De i"})

    def test_no_blocks(self):
        self.assertEqual(lyrics.truth_verses(r"Sop = \relative c' { c4 d }"), {})

    def test_refuses_what_it_does_not_cover(self):
        for text in (r'A = \lyricmode { a } B = \lyricmode { b }',                 # no stanza
                     r'A = \lyricmode { \set stanza = "1." a } '
                     r'B = \lyricmode { \set stanza = "1." b }',                   # twice
                     r'A = \lyricmode { a \markup { b } }',
                     r'A = \lyricmode { a \repeat volta 2 { b } }',
                     r'A = \lyricmode { a -- }',
                     r'A = \lyricmode { -- a }',
                     r'A = \lyricmode { \set stanza = "one" a }',
                     r'A = \lyricmode { a b'):
            with self.assertRaises(ValueError, msg=text):
                lyrics.truth_verses(text)


class Normalisation(unittest.TestCase):
    def test_letters(self):
        self.assertEqual(lyrics.letters("1. Änn-chen von’Tha - rau, groß!\n"),
                         "ännchenvontharaugroß")
        # a decomposed umlaut is the same letter as a composed one
        self.assertEqual(lyrics.letters("Änn"), lyrics.letters("Änn"))
        self.assertEqual(lyrics.letters(" 12 .,- "), "")

    def test_words_join_at_hyphens(self):
        self.assertEqual(lyrics.words("Tha-rau See - le Ver -kno- ti–gung"),
                         ["tharau", "seele", "verknotigung"])
        # a hyphen at a line end joins with the next line
        self.assertEqual(lyrics.words("bei ein-\nan-der zu stahn."),
                         ["bei", "einander", "zu", "stahn"])

    def test_words_end_at_spaces_punctuation_and_digits(self):
        self.assertEqual(lyrics.words("Leben,mein Gut.Du 2.Sturmwind"),
                         ["leben", "mein", "gut", "du", "sturmwind"])

    def test_words_drop_apostrophes(self):
        self.assertEqual(lyrics.words("Sonn', geht’s von’Tharau"), ["sonn", "gehts", "vontharau"])

    def test_words_of_nothing(self):
        self.assertEqual(lyrics.words(" - 1. ,"), [])


class Lcs(unittest.TestCase):
    def test_pairs(self):
        self.assertEqual(lyrics.lcs_pairs("abcde", "xbxdx"), [(1, 1), (3, 3)])
        self.assertEqual(lyrics.lcs_pairs("", "abc"), [])
        self.assertEqual(lyrics.lcs_pairs(["a", "b"], ["b", "a"]), [(0, 1)])

    def test_length_is_that_of_a_longest_common_subsequence(self):
        self.assertEqual(len(lyrics.lcs_pairs("AGGTAB", "GXTXAYB")), 4)
        pairs = lyrics.lcs_pairs("abcbdab", "bdcaba")
        self.assertEqual(len(pairs), 4)
        self.assertEqual(pairs, sorted(pairs))
        self.assertTrue(all("abcbdab"[i] == "bdcaba"[j] for i, j in pairs))


class Measures(unittest.TestCase):
    TRUTH = "Ännchen von Tharau ist, die mir gefällt,"

    def test_perfect_reading(self):
        s = lyrics.score_verse(self.TRUTH, "Änn-chen von Tha-rau ist, die mir ge-fällt,")
        self.assertEqual(s["letters"], {"matched": 32, "truth": 32, "read": 32, "percent": 100.0})
        self.assertEqual(s["words"], {"matched": 7, "truth": 7, "read": 7, "percent": 100.0,
                                      "missed": []})

    def test_lost_word_spaces_cost_words_not_letters(self):
        s = lyrics.score_verse(self.TRUTH, "Ännchen vonTha-rau ist, diemir ge-fällt,")
        self.assertEqual(s["letters"]["matched"], 32)
        self.assertEqual(s["words"]["matched"], 3)
        self.assertEqual(s["words"]["read"], 5)
        self.assertEqual(s["words"]["missed"], ["von", "tharau", "die", "mir"])

    def test_a_wrong_letter_costs_the_letter_and_the_word(self):
        s = lyrics.score_verse(self.TRUTH, "Annchen von Tharau ist, die mir gefällt,")
        self.assertEqual((s["letters"]["matched"], s["letters"]["truth"]), (31, 32))
        self.assertEqual(s["letters"]["percent"], 96.9)
        self.assertEqual(s["words"]["missed"], ["ännchen"])

    def test_surplus_letters_and_words_are_counted_but_not_charged(self):
        s = lyrics.score_verse("von Tharau", "E | von x Tharau qq")
        self.assertEqual(s["letters"], {"matched": 9, "truth": 9, "read": 13, "percent": 100.0})
        self.assertEqual((s["words"]["matched"], s["words"]["read"]), (2, 5))

    def test_words_must_come_in_order(self):
        s = lyrics.score_verse("du meine Seele", "Seele meine du")
        self.assertEqual(s["words"]["matched"], 1)
        s = lyrics.score_verse("mein Gut und mein Geld", "Geld und mein Gut mein")
        self.assertEqual(s["words"]["matched"], 3)          # mein Gut ... mein

    def test_empty_sides(self):
        s = lyrics.score_verse("von Tharau", "")
        self.assertEqual((s["letters"]["matched"], s["words"]["matched"]), (0, 0))
        self.assertEqual(s["words"]["missed"], ["von", "tharau"])
        s = lyrics.score_verse("", "von")
        self.assertIsNone(s["letters"]["percent"])
        self.assertIsNone(s["words"]["percent"])

    def test_measure_per_verse_and_overall(self):
        truth = {1: "Ännchen von Tharau", 2: "Käm alles Wetter gleich", 3: "Recht als ein"}
        reading = {"verses": {1: ["Änn-chen von Tha-", "rau"],          # joined over the lines
                              2: ["Käm al-les Wetter gleieh"],
                              4: ["Recht als ein"]},                    # right text, wrong verse
                   "unassigned": ["E | 1", "q"]}
        m = lyrics.measure(truth, reading)
        self.assertEqual(sorted(m["verses"]), ["1", "2", "3"])
        self.assertEqual(m["verses"]["1"]["words"]["matched"], 3)
        self.assertEqual(m["verses"]["2"]["letters"]["matched"], 19)
        self.assertEqual(m["verses"]["2"]["words"]["missed"], ["gleich"])
        self.assertEqual(m["verses"]["3"]["letters"]["matched"], 0)
        self.assertEqual(m["letters"], {"matched": 35, "truth": 47, "percent": 74.5})
        self.assertEqual(m["words"], {"matched": 6, "truth": 10, "percent": 60.0})
        self.assertEqual(m["unassigned_lines"], 2)
        self.assertEqual(m["verses_not_in_truth"], [4])

    def test_measure_accepts_verse_numbers_as_strings(self):
        m = lyrics.measure({1: "von Tharau"}, {"verses": {"1": ["von Tharau"]}, "unassigned": []})
        self.assertEqual(m["words"]["percent"], 100.0)

    def test_truth_file_to_measure(self):
        truth = lyrics.truth_verses(LY)
        reading = {"verses": {1: ["4. Ännchen vonTha-rau ist, diemir ge-fällt, sieistmein",
                                  "Le-ben,mein Licht, mei - ne Sonn."]}, "unassigned": []}
        m = lyrics.measure(truth, reading)
        self.assertEqual(m["verses"]["1"]["letters"]["percent"], 100.0)
        self.assertEqual(m["verses"]["1"]["words"]["missed"],
                         ["von", "tharau", "die", "mir", "sie", "ist", "mein"])
        self.assertEqual(m["verses"]["2"]["words"]["matched"], 0)


class BaselineReaderParts(unittest.TestCase):
    def test_band_rect(self):
        # a box 600 wide and 500 high with its top left corner at (200, 1000)
        self.assertEqual(lyrics.band_rect((0.5, 0.3125, 0.6, 0.125), 1000, 4000),
                         (150, 1115, 850, 1345))
        # cut at the page edge
        self.assertEqual(lyrics.band_rect((0.5, 0.5, 1.0, 1.0), 100, 100), (0, 23, 100, 69))

    def test_tsv_lines(self):
        head = "\t".join(["level", "page_num", "block_num", "par_num", "line_num", "word_num",
                          "left", "top", "width", "height", "conf", "text"])
        rows = [head,
                "4\t1\t1\t1\t2\t0\t10\t60\t200\t30\t-1\t",
                "5\t1\t1\t1\t2\t1\t10\t60\t20\t30\t90.4\t2.",
                "5\t1\t1\t1\t2\t2\t40\t62\t170\t26\t80.4\tKäm",
                "5\t1\t1\t1\t1\t1\t12\t10\t20\t30\t50.0\t1.",
                "5\t1\t1\t1\t1\t2\t40\t8\t60\t30\t60.0\tÄnn-chen",
                "5\t1\t1\t1\t1\t3\t110\t12\t10\t30\t95.0\t "]
        self.assertEqual(lyrics.tsv_lines("\n".join(rows) + "\n"), [
            {"text": "1. Änn-chen", "conf": 55, "box": [12, 8, 100, 40]},
            {"text": "2. Käm", "conf": 85, "box": [10, 60, 210, 90]}])

    def test_assign_verses_counts_the_lines_that_start_with_a_number(self):
        texts = ["ee | Wr", "4. Ännchen von", "E 2.Käm al-les", "3 3. Recht als", "; 4 n x",
                 "12 . Wür-dest"]
        lines = lyrics.assign_verses([{"text": t} for t in texts])
        self.assertEqual([ln["verse"] for ln in lines], [None, 1, 2, 3, None, 4])
        self.assertEqual([ln["number_read"] for ln in lines], [None, 4, 2, 3, None, 12])
        self.assertEqual([ln["text"] for ln in lines],
                         ["ee | Wr", "Ännchen von", "Käm al-les", "Recht als", "; 4 n x",
                          "Wür-dest"])
        self.assertEqual([ln["flags"] for ln in lines],
                         [[], ["stanza_number"], [], [], [], ["stanza_number"]])
        self.assertEqual(lines[2]["raw"], "E 2.Käm al-les")

    def test_description_names_the_settings(self):
        text = " ".join(lyrics.baseline_description())
        self.assertIn("23 % to 69 %", text)
        self.assertIn("--psm 6", text)


if __name__ == "__main__":
    unittest.main()
