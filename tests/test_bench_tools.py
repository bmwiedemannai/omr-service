"""Unit tests for the readers and the comparison the bench relies on."""
import importlib.util
import json
import os
import sys
import tempfile
import unittest
from collections import Counter
from fractions import Fraction as F

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)
from omrpipe import compare, lytruth, musicxml, shape  # noqa: E402


def bench_module(name):
    """bench/<name>.py; the bench is a directory of scripts, not a package."""
    spec = importlib.util.spec_from_file_location(f"bench_{name}",
                                                  os.path.join(REPO, "bench", f"{name}.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


make_cases = bench_module("make_cases")
bench_run = bench_module("run")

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
    return parts([measures], [staves])


def parts(measures_of_parts, staves=None):
    """A score of several parts; staves: the number of staves of each (default 1)."""
    out = []
    for p, measures in enumerate(measures_of_parts):
        n = staves[p] if staves else 1
        head = (f"<attributes><divisions>2</divisions><staves>{n}</staves></attributes>"
                '<attributes><clef number="1"><sign>G</sign><line>2</line></clef>'
                "<key><fifths>-2</fifths></key><time><beats>3</beats><beat-type>4</beat-type></time>"
                "</attributes>")
        body = "".join(f'<measure number="{i + 1}">{head if i == 0 else ""}{m}</measure>'
                       for i, m in enumerate(measures))
        out.append(f'<part id="P{p + 1}">{body}</part>')
    names = "".join(f'<score-part id="P{p + 1}"><part-name>{"Piano" if p == 0 else ""}</part-name>'
                    "</score-part>" for p in range(len(out)))
    return (f'<?xml version="1.0"?><score-partwise><part-list>{names}</part-list>'
            f'{"".join(out)}</score-partwise>')


BACK = "<backup><duration>6</duration></backup>"


def bar(*steps, staff=1, voice=1, octave=4):
    """Three quarters of a 3/4 bar on the given steps."""
    return "".join(note(s, octave, 2, voice, staff) for s in steps)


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


class CompareMusicXml(Files):
    """compare_musicxml: the truth is a notation file."""
    def run_compare(self, truth, reading, staves=None):
        return compare.compare_musicxml(self.write("truth.musicxml", truth),
                                        self.write("read.musicxml", reading), staves)

    def test_two_parts_of_the_truth_against_one_part_with_two_staves(self):
        truth = parts([[bar("A", "B", "C"), bar("D", "E", "F")],
                       [bar("C", "D", "E", octave=3), bar("F", "G", "A", octave=3)]])
        read = score([bar("A", "B", "C") + BACK + bar("C", "D", "E", staff=2, voice=2, octave=3),
                      bar("D", "E", "F") + BACK + bar("F", "G", "A", staff=2, voice=2, octave=3)],
                     staves=2)
        r = self.run_compare(truth, read)
        self.assertEqual((r["staves_truth"], r["staves_read"]), (2, 2))
        self.assertEqual((r["right"], r["right_with_duration"], r["right_pitch"],
                          r["noteheads_truth"], r["noteheads_read"]), (12, 12, 12, 12, 12))
        self.assertEqual((r["f1"], r["f1_with_duration"], r["differences"]), (1.0, 1.0, []))
        self.assertTrue(r["staves_fit"])
        self.assertEqual([(s["staff"], s["right"], s["bars_truth"], s["bars_read"])
                          for s in r["staves"]], [(1, 6, 2, 2), (2, 6, 2, 2)])
        self.assertNotIn("lines", r)                # voice lines are a matter of compare()

    def test_wrong_pitch_wrong_duration_and_the_onsets_it_moves(self):
        truth = score([bar("A", "B", "C"), bar("D", "E", "F")])
        # bar 1: G instead of B; bar 2: the first note an eighth, so the others come early
        read = score([bar("A", "G", "C"),
                      note("D", 4, 1, 1) + note("E", 4, 2, 1) + note("F", 4, 2, 1)])
        r = self.run_compare(truth, read)
        self.assertEqual((r["right"], r["right_with_duration"], r["right_pitch"]), (3, 2, 5))
        self.assertEqual(r["differences"], [
            {"staff": 1, "bar": 1, "missing": ["1:B4/1"], "extra": ["1:G4/1"]},
            {"staff": 1, "bar": 2, "missing": ["0:D4/1", "1:E4/1", "2:F4/1"],
             "extra": ["0.5:E4/1", "0:D4/0.5", "1.5:F4/1"]}])

    def test_of_a_tied_note_only_the_start_counts(self):
        tied = note("C", 4, 2, 1, tie="start") + note("C", 4, 2, 1, tie="stop") + note("D", 4, 2, 1)
        r = self.run_compare(score([tied]), score([tied]))
        self.assertEqual((r["right"], r["noteheads_truth"], r["noteheads_read"]), (2, 2, 2))
        r = self.run_compare(score([tied]), score([bar("C", "C", "D")]))     # the tie not seen
        self.assertEqual((r["right"], r["noteheads_truth"], r["noteheads_read"]), (2, 2, 3))
        self.assertEqual(r["differences"], [{"staff": 1, "bar": 1, "missing": [], "extra": ["1:C4/1"]}])

    def test_a_notehead_two_voices_share_counts_once(self):
        both = bar("A", "B", "C") + BACK + bar("A", "G", "C", voice=2)
        r = self.run_compare(score([both]), score([bar("A", "B", "C") + BACK
                                                   + note("G", 4, 2, 2, rest=True) + note("G", 4, 2, 2)]))
        self.assertEqual((r["right"], r["noteheads_truth"], r["noteheads_read"]), (4, 4, 4))

    def test_a_bar_the_reading_lacks_costs_one_bar(self):
        bars = [bar("A", "B", "C"), bar("D", "E", "F"), bar("G", "A", "B"), bar("C", "E", "G")]
        r = self.run_compare(score(bars), score(bars[:1] + bars[2:]))
        self.assertEqual((r["right"], r["noteheads_truth"], r["noteheads_read"]), (9, 12, 9))
        self.assertEqual([(d["bar"], len(d["missing"]), d["extra"]) for d in r["differences"]],
                         [(2, 3, [])])
        r = self.run_compare(score(bars[:1] + bars[2:]), score(bars))       # one bar too many
        self.assertEqual(r["right"], 9)
        self.assertEqual([(d["bar"], d["missing"], len(d["extra"])) for d in r["differences"]],
                         [(None, [], 3)])

    def test_a_different_number_of_staves_is_reported_not_fatal(self):
        two = parts([[bar("A", "B", "C")], [bar("C", "D", "E")]])
        one = score([bar("A", "B", "C")])
        r = self.run_compare(two, one)                  # the reading lacks a staff
        self.assertEqual((r["staves_truth"], r["staves_read"]), (2, 1))
        self.assertEqual((r["right"], r["noteheads_truth"], r["noteheads_read"]), (3, 6, 3))
        self.assertEqual([s.get("only_in") for s in r["staves"]], [None, "truth"])
        self.assertFalse(r["staves_fit"])
        self.assertEqual(r["differences"], [])          # a lone staff is not listed bar by bar
        r = self.run_compare(one, two)                  # the reading has one too many
        self.assertEqual((r["right"], r["noteheads_truth"], r["noteheads_read"]), (3, 3, 6))
        self.assertEqual([s.get("only_in") for s in r["staves"]], [None, "reading"])
        self.assertEqual(r["f1"], round(2 * 3 / 9, 4))

    def test_a_truth_that_holds_only_some_of_the_printed_staves(self):
        choir = parts([[bar("A", "B", "C")], [bar("C", "D", "E")]])
        page = parts([[bar("A", "B", "C")], [bar("F", "F", "F")], [bar("C", "D", "E")]])
        r = self.run_compare(choir, page, staves=[1, 3])
        self.assertEqual((r["right"], r["noteheads_truth"], r["noteheads_read"]), (6, 6, 6))
        self.assertEqual((r["staves_truth"], r["staves_read"], r["staves_compared"]), (2, 3, [1, 3]))
        self.assertEqual([s["staff_read"] for s in r["staves"]], [1, 3])
        r = self.run_compare(choir, page, staves=[1, 4])            # the page has no staff 4
        self.assertEqual((r["right"], r["staves"][1]["only_in"]), (3, "truth"))
        with self.assertRaises(ValueError):
            self.run_compare(choir, page, staves=[1])

    def test_a_staff_read_an_octave_off_is_wrong_and_named(self):
        r = self.run_compare(score([bar("A", "B", "C", octave=3)]), score([bar("A", "B", "C")]))
        self.assertEqual((r["right"], r["right_pitch"]), (0, 0))
        self.assertEqual(r["staves"][0]["octave"], {"shift": -12, "right": 3})
        r = self.run_compare(score([bar("A", "B", "C")]), score([bar("A", "B", "C")]))
        self.assertNotIn("octave", r["staves"][0])
        # one note of three that fits an octave off is chance, not a clef
        r = self.run_compare(score([bar("A", "B", "C", octave=3)]),
                             score([note("A", 4, 2, 1) + note("D", 4, 2, 1) + note("E", 4, 2, 1)]))
        self.assertNotIn("octave", r["staves"][0])


class Cases(Files):
    """bench/make_cases.py and the parts of bench/run.py that need no engine."""
    SYSTEM = {"id": "m1-S-b007-sys2-clean", "kind": "system", "voice": "S", "bars": [7, 8],
              "time": "3/4", "key": -1, "clef": '"treble_8"', "png": "x/work/synth/clean/1-S/a.png",
              "events": [{"bar": 7, "on": "0", "midi": None, "dur": "1", "tie": False},
                         {"bar": 7, "on": "1", "midi": 70, "dur": "1", "tie": False},
                         {"bar": 7, "on": "2", "midi": 61, "dur": "1", "tie": True},
                         {"bar": 8, "on": "0", "midi": 61, "dur": "1/2", "tie": False},
                         {"bar": 8, "on": "2", "midi": 60, "dur": "1", "tie": True}]}
    PIANO = {"id": "rnd00001-piano-clean", "kind": "random", "texture": "piano", "bars": 1,
             "time": "2/4", "key": 2, "minor": True, "clef": "piano", "system": True,
             "png": "x/work/synth/clean/900-R/rnd00001-piano.png",
             "voices": {"rh": [{"bar": 0, "pitches": [[32, 1]], "dur": "1", "tie": True},
                               {"bar": 0, "pitches": [[32, 1]], "dur": "1", "tie": False}],
                        "rh2": [{"bar": 0, "pitches": [], "dur": "3/2"},
                                {"bar": 0, "pitches": [[28, 0]], "dur": "1/2", "tie": False}],
                        "lh": [{"bar": 0, "pitches": [[21, 0], [25, -1]], "dur": "3/4", "tie": True},
                               {"bar": 0, "pitches": [[21, 0], [26, 0]], "dur": "5/4", "tie": False}]}}

    def read(self, row):
        text = make_cases.truth_musicxml(row)
        return text, musicxml.read(self.write(row["id"] + ".musicxml", text))

    def test_truth_of_a_line_of_real_bars(self):
        text, s = self.read(self.SYSTEM)
        self.assertEqual((s.bars, s.staves), ([2], [1]))
        self.assertEqual({(a.kind, a.value) for a in s.attrs},
                         {("clef", "G2-8"), ("key", "-1"), ("time", "3/4")})
        self.assertIn("<step>B</step><alter>-1</alter><octave>4</octave>", text)   # flats in a flat key
        got = [(n.bar, n.onset, n.midi, n.dur) for n in musicxml.sounding(s.notes)]
        # the tied D flat counts once; the gap in bar 2 is a rest; the last tie leads nowhere
        self.assertEqual(got, [(0, F(1), 70, F(1)), (0, F(2), 61, F(1)), (1, F(2), 60, F(1))])
        self.assertEqual([(n.tie_start, n.tie_stop) for n in s.notes if n.midi is not None],
                         [(False, False), (True, False), (False, True), (False, False)])
        self.assertEqual(sum(n.dur for n in s.notes if n.bar == 1), F(3))

    def test_truth_of_a_random_piano_page(self):
        _text, s = self.read(self.PIANO)
        self.assertEqual((s.bars, s.staves), ([1], [2]))
        self.assertEqual({(a.kind, a.staff, a.value) for a in s.attrs if a.kind == "clef"},
                         {("clef", 1, "G2"), ("clef", 2, "F4")})
        got = sorted((n.staff, n.voice, n.onset, n.midi, n.dur, n.tie_stop)
                     for n in s.notes if n.midi is not None)
        self.assertEqual(got, [
            (1, "1", F(0), 68, F(1), False), (1, "1", F(1), 68, F(1), True),     # G sharp 4, tied
            (1, "2", F(3, 2), 60, F(1, 2), False),                                # C4
            # of the chord only the note that stays is tied
            (2, "3", F(0), 48, F(3, 4), False), (2, "3", F(0), 54, F(3, 4), False),
            (2, "3", F(3, 4), 48, F(5, 4), True), (2, "3", F(3, 4), 57, F(5, 4), False)])
        r = compare.compare_musicxml(os.path.join(self.tmp.name, "rnd00001-piano-clean.musicxml"),
                                     os.path.join(self.tmp.name, "rnd00001-piano-clean.musicxml"))
        self.assertEqual((r["right"], r["noteheads_truth"], r["staves_truth"]), (5, 5, 2))

    def test_no_truth_from_a_page_kind_whose_labels_do_not_say_the_bars(self):
        with self.assertRaises(ValueError):
            make_cases.truth_musicxml({**self.SYSTEM, "kind": "rhythm"})

    def test_rows_that_occur_twice_with_different_content_are_left_out(self):
        rows = [self.SYSTEM, self.PIANO, self.PIANO, {**self.SYSTEM, "key": 3}]
        path = self.write("labels.jsonl", "".join(json.dumps(r) + "\n" for r in rows))
        self.assertEqual(sorted(make_cases.label_rows(path)), ["rnd00001-piano-clean"])

    def test_the_choice_of_pages_follows_the_order_of_the_ids(self):
        def row(ident, **more):
            base = {"id": ident, "bars": 4, "key": 0, "system": True, "clef": "treble",
                    "png": f"../work/synth/clean/9-X/{ident}.png", "voices": {"v": []}}
            return {**base, **more}
        real = {"kind": "system", "bars": [1, 2, 3, 4]}
        rows = [row("a-long", **{**real, "bars": [1, 2, 3, 4, 5, 6, 7]}, voice="S"),
                row("b-no-old-style", **real, voice="S"),
                row("c-sop", **real, voice="S"), row("d-sop", **real, voice="S"),
                row("e-tenor", **real, voice="B", clef='"treble_8"'),
                row("f-bass", **real, voice="B", clef="bass"),
                row("g-short", kind="random", texture="mono", system=False),
                row("h-tuplet", kind="random", texture="mono",
                    voices={"v": [{"bar": 0, "pitches": [], "dur": "1/3", "tuplet": 3}]}),
                row("i-mono", kind="random", texture="mono"),
                row("j-many-flats", kind="random", texture="duet", key=-6),
                row("k-duet", kind="random", texture="duet", voices={"up": [], "down": []}),
                row("l-piano", kind="random", texture="piano", clef="piano",
                    voices={"rh": [], "lh": []}),
                row("m-piano", kind="random", texture="piano", clef="piano",
                    voices={"rh": [], "rh2": [], "lh": []})]
        files = {f"clean/9-X/{r['id']}.png" for r in rows} | {
            "clean/9-X-hist/c-sop-h.png", "clean/9-X-hist/d-sop-h.png"}
        got = make_cases.pick({r["id"]: r for r in rows}, files.__contains__)
        self.assertEqual([(image, ident) for _what, image, ident in got], [
            ("clean/9-X/c-sop.png", "c-sop"), ("clean/9-X-hist/c-sop-h.png", "c-sop"),
            ("clean/9-X/f-bass.png", "f-bass"), ("clean/9-X/i-mono.png", "i-mono"),
            ("clean/9-X/k-duet.png", "k-duet"), ("clean/9-X/m-piano.png", "m-piano")])

    def test_paths_of_the_cases(self):
        self.assertEqual(make_cases.resolve("/music", "sheetscan/bench/sample/p1.png"),
                         "/music/sheetscan/bench/sample/p1.png")
        self.assertEqual(make_cases.resolve("/music", "./truth/a.musicxml"),
                         os.path.join(REPO, "bench", "truth", "a.musicxml"))

    def test_the_cases_file(self):
        cases = make_cases.load_cases()
        names = [c["name"] for c in cases]
        self.assertEqual(len(names), len(set(names)))
        for c in cases:
            truth = c.get("truth", {})
            self.assertIn(truth.get("kind", "ly"), ("ly", "musicxml"), c["name"])
            if truth.get("file", "").startswith("./"):
                self.assertTrue(os.path.exists(make_cases.resolve("/nowhere", truth["file"])), c["name"])
            if "make" in c:
                self.assertTrue(c["images"][0].startswith("./out/data/"), c["name"])
                self.assertIn(c["make"]["degrade"], make_cases.DEGRADE)
                self.assertRegex(c["make"]["pixels"], "^[0-9a-f]{64}$")
                self.assertTrue(c["make"]["seed"])

    def test_the_truth_files_in_git_are_what_the_labels_give(self):
        # only where the corpus is at hand; elsewhere there is nothing to compare with
        root, rows = make_cases.ROOT, {}
        for c in make_cases.load_cases():
            labels = c.get("truth", {}).get("labels")
            if not labels or not os.path.exists(make_cases.resolve(root, labels[0])):
                continue
            if labels[0] not in rows:
                rows[labels[0]] = make_cases.label_rows(make_cases.resolve(root, labels[0]))
            row = rows[labels[0]][labels[1]]
            with open(make_cases.resolve(root, c["truth"]["file"]), encoding="utf-8") as f:
                self.assertEqual(f.read(), make_cases.truth_musicxml(row), c["name"])

    def test_run_takes_both_kinds_of_truth_and_shows_them_in_the_same_columns(self):
        ly = self.write("t.ly", "\\time 3/4\nUp = \\relative c'' { a4 b c }\n")
        truth = self.write("t.musicxml", score([bar("A", "B", "C")]))
        read = self.write("r.musicxml", parts([[bar("A", "B", "D")], [bar("C", "C", "C")]]))
        a = bench_run.compare_truth({"file": ly, "staves": [["Up"]]}, "/", read)
        b = bench_run.compare_truth({"kind": "musicxml", "file": truth}, "/", read)
        self.assertEqual((a["right"], b["right"], b["noteheads_read"]), (2, 2, 6))
        with self.assertRaises(ValueError):
            bench_run.compare_truth({"kind": "abc", "file": truth}, "/", read)
        found = compare.describe(read)
        md = bench_run.markdown("engine@1", [
            {"name": "one", "found": found, "expect": {}, "truth": a},
            {"name": "two", "found": found, "expect": {}, "truth": b}])
        self.assertIn("| one |  |  |  |  |  |  |  | 2 of 3 (2), 3 read |", md)
        self.assertIn("| two |  |  |  |  |  |  |  | 2 of 3 (2), 6 read, 2 by pitch; "
                      "**staves do not fit**: 2 (only in the reading) |", md)
        self.assertIn("## one: bars that differ from the truth", md)
        self.assertIn("## two: the staves do not fit\n\n- the truth has 1, the reading 2;", md)
        self.assertNotIn("## two: bars that differ", md)


if __name__ == "__main__":
    unittest.main()
