"""Unit tests for omrpipe editions (one reading from two editions, bar by bar) and scans
(the better scan of a work from a sample of pages)."""
import hashlib
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from omrpipe import editions as E, musicxml, scans as S, work  # noqa: E402


def entry(bar, tokens, risk=0.0, agrees=True, fill_ok=True, marks=(), ink=()):
    return {"bar": bar, "key": E.key_of(tokens), "tokens": list(tokens), "notes": bool(tokens),
            "risk": risk, "agrees": agrees, "fill_ok": fill_ok, "ink": list(ink), "marks": list(marks),
            "page": 1}


C4 = ["0:C4/1", "1:D4/1", "2:E4/1", "3:F4/1"]
C5 = ["0:C5/1", "1:D5/1", "2:E5/1", "3:F5/1"]
G4 = ["0:G4/2", "2:G4/2"]


class Notes(unittest.TestCase):
    def test_parse_and_same(self):
        self.assertEqual(E.parse("1.5:Bb4/0.5")[1], 70)
        self.assertEqual(E.parse("0:C#5/1")[1], 73)
        self.assertIsNone(E.parse("0:r/4")[1])
        self.assertTrue(E.same(E.key_of(C4), E.key_of(C5)))          # a whole-bar octave
        self.assertFalse(E.same(E.key_of(C4), E.key_of(G4)))
        self.assertTrue(E.same(E.key_of([]), E.key_of(["0:r/4"])))
        self.assertIsNone(E.same(None, E.key_of(C4)))

    def test_doubts(self):
        self.assertEqual(E.doubts(entry(1, C4)), [])
        self.assertTrue(E.doubts(entry(1, C4, risk=0.3)))
        self.assertTrue(E.doubts(entry(1, C4, agrees=False)))
        self.assertTrue(E.doubts(entry(1, C4, agrees=None)))
        self.assertTrue(E.doubts(entry(1, C4, marks=["bar.length"])))
        self.assertTrue(E.doubts(entry(1, C4, ink=["ink.dot_unclaimed"])))
        # the map reader's own fill is not a default check, but can be asked for
        self.assertEqual(E.doubts(entry(1, C4, fill_ok=False)), [])
        self.assertTrue(E.doubts(entry(1, C4, fill_ok=False), checks=E.CHECKS_ALL))
        self.assertEqual(E.doubts(entry(1, C4, agrees=False), checks=("risk",)), [])


class Choose(unittest.TestCase):
    def test_statuses(self):
        good, bad = entry(1, C4, risk=0.01), entry(1, G4, risk=0.5)
        c = E.choose(good, entry(1, C4, risk=0.0), True)
        self.assertEqual((c["status"], c["mark"], c["take"]), ("both_pass", False, "b"))
        c = E.choose(good, entry(1, G4, risk=0.02), False)
        self.assertEqual((c["status"], c["mark"]), ("both_pass_differ", True))
        c = E.choose(bad, good, False)
        self.assertEqual((c["status"], c["mark"], c["take"]), ("b_passes", False, "b"))
        c = E.choose(good, bad, False)
        self.assertEqual((c["status"], c["mark"], c["take"]), ("a_passes", False, "a"))
        c = E.choose(bad, entry(1, C4, risk=0.4), False)
        self.assertEqual((c["status"], c["mark"]), ("both_doubtful", True))
        twin = entry(1, G4, risk=0.6)
        self.assertTrue(E.choose(bad, twin, True)["mark"])
        self.assertFalse(E.choose(bad, twin, True, agree_clears=True)["mark"])
        c = E.choose(None, bad, None)
        self.assertEqual((c["status"], c["mark"], c["take"]), ("only_b", True, "b"))
        c = E.choose(good, None, None)
        self.assertEqual((c["status"], c["mark"]), ("only_a", False))


class Align(unittest.TestCase):
    def test_a_lost_page_is_one_gap(self):
        tunes = [C4, G4, ["0:A4/4"], ["0:B4/4"], ["0:D5/2", "2:E5/2"], ["0:F4/4"], ["0:E4/4"]]
        a = [{"S": entry(i + 1, t)} for i, t in enumerate(tunes)]
        b = [{"S": entry(i + 1, t)} for i, t in enumerate(tunes[:2] + tunes[5:])]   # bars 3-5 not read
        pairs = E.align(a, b)
        self.assertEqual(pairs, [(1, 1), (2, 2), (3, None), (4, None), (5, None), (6, 3), (7, 4)])

    def test_layout_group(self):
        # A prints the soloist on the Solo staff, B on the tenor staff: one group choice
        a = [{"Solo": entry(1, C4, risk=0.5), "T": entry(1, [])}]
        b = [{"Solo": entry(1, []), "T": entry(1, C4, risk=0.0)}]
        rows = E.merge_movement(a, b, [(1, 1)], ["Solo", "T"])
        p = rows[0]["parts"]
        self.assertEqual(p["Solo"]["take"], "b")
        self.assertEqual(p["T"]["take"], "b")
        self.assertTrue(p["T"]["group"])
        self.assertTrue(p["T"]["agree"])
        self.assertFalse(p["T"]["mark"])


def score_xml(parts):
    """A small MusicXML score: parts = [[[(step, octave, duration in quarters)], ...bars], ...]."""
    out = ['<?xml version="1.0" encoding="UTF-8"?>', '<score-partwise version="4.0"><part-list>']
    out += [f'<score-part id="P{i + 1}"><part-name>p{i + 1}</part-name></score-part>' for i in range(len(parts))]
    out.append('</part-list>')
    for i, bars in enumerate(parts):
        out.append(f'<part id="P{i + 1}">')
        for n, notes in enumerate(bars, 1):
            out.append(f'<measure number="{n}">')
            if n == 1:
                out.append('<attributes><divisions>2</divisions><key><fifths>0</fifths></key>'
                           '<time><beats>4</beats><beat-type>4</beat-type></time>'
                           '<clef><sign>G</sign><line>2</line></clef></attributes>')
            for step, octave, q in notes:
                out.append(f'<note><pitch><step>{step}</step><octave>{octave}</octave></pitch>'
                           f'<duration>{int(q * 2)}</duration><voice>1</voice><type>quarter</type></note>')
            out.append('</measure>')
        out.append('</part>')
    out.append('</score-partwise>')
    return "\n".join(out)


def digest(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def write(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(obj if isinstance(obj, str) else json.dumps(obj))


MANIFEST = {"version": 1, "work": {"title": "W"},
            "parts": [{"id": "S", "name": "S", "clef": "G2"}, {"id": "A", "name": "A", "clef": "G2"}],
            "movements": [{"nr": 1, "title": "one"}],
            "sources": {"good": {"file": "g.pdf", "movements": {"1": {"pages": [1, 1]}}},
                        "old": {"file": "o.pdf", "movements": {"1": {"pages": [1, 1]}}}}}


class Run(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        path = os.path.join(self.tmp.name, "work.json")
        write(path, MANIFEST)
        self.work = work.load(path)
        q = lambda s, o: [(s, o, 1)] * 4
        # good: bar 2 of S doubtful (homr and reader differ); old: bar 2 right and passes
        self.job("good", [[q("C", 4), q("E", 4)], [q("G", 4), q("A", 4)]],
                 {"S": [(0.0, True), (0.6, False)], "A": [(0.0, True), (0.0, True)]})
        self.job("old", [[q("C", 4), q("D", 4)], [q("G", 4), q("A", 4)]],
                 {"S": [(0.0, True), (0.0, True)], "A": [(0.0, True), (0.0, True)]})

    def job(self, src, parts, risk):
        d = work.job_dir(self.work, src, 1)
        write(os.path.join(d, "out", "score.musicxml"), score_xml(parts))
        wb, rd = {}, {"bars": {}}
        for pi, (pid, bars) in enumerate(zip(("S", "A"), parts)):
            wb[pid] = []
            for n, notes in enumerate(bars, 1):
                toks = [musicxml.fmt(i, 12 * (o + 1) + E.STEPS[s], 1) for i, (s, o, _q) in enumerate(notes)]
                r, ag = risk[pid][n - 1]
                wb[pid].append({"bar": n, "notes": toks, "risk": r, "marks": [], "page": 1, "shown": True})
                rd["bars"][f"P{pi + 1}/s1/b{n}"] = {"agrees": ag, "fill_ok": True, "conf": 1.0, "reading": ""}
        write(os.path.join(d, "out", "work-bars.json"), wb)
        write(os.path.join(d, "out", "reader.json"), rd)

    def test_merge_and_bytes(self):
        out = os.path.join(self.tmp.name, "merged")
        s = E.run(self.work, "good", "old", ["1"], out)
        m = s["movements"]["1"]
        self.assertEqual(m["status"], {"both_pass": 3, "b_passes": 1})
        self.assertEqual(m["marked"], 0)
        self.assertTrue(m["musicxml"])
        with open(os.path.join(out, "m01.editions.json"), encoding="utf-8") as f:
            rows = json.load(f)["bars"]
        self.assertEqual(rows[1]["parts"]["S"]["edition"], "old")
        sc = musicxml.read(os.path.join(out, "m01.musicxml"))
        self.assertEqual(sc.bars, [2, 2])
        bar2_s = sorted(n.midi for n in sc.notes if n.part == 0 and n.bar == 1)
        self.assertEqual(bar2_s, [62] * 4)                      # D4 from the old print
        first = {f: digest(os.path.join(out, f)) for f in os.listdir(out)}
        E.run(self.work, "good", "old", ["1"], out)
        again = {f: digest(os.path.join(out, f)) for f in os.listdir(out)}
        self.assertEqual(first, again)


class Scans(unittest.TestCase):
    def test_staff_lines(self):
        import numpy as np
        page = np.full((400, 300), 255, dtype=np.uint8)
        for staff in range(3):
            for line in range(5):
                page[40 + staff * 100 + line * 8, 20:280] = 0
        page[350, 100:120] = 0                                   # a short rule is no staff line
        self.assertEqual(S.staff_lines(page), 15)
        self.assertEqual(S.staff_lines(np.full((50, 50), 255, dtype=np.uint8)), 0)

    def test_page_order_is_fixed(self):
        self.assertEqual(S.page_order(20, 1, "ama"), S.page_order(20, 1, "ama"))
        self.assertNotEqual(S.page_order(20, 1, "ama"), S.page_order(20, 1, "bh"))
        self.assertEqual(sorted(S.page_order(20, 1, "x", 5, 12)), list(range(5, 13)))

    def test_rank(self):
        def pg(bars, marked, words, agree, read=True):
            return {"read": read, "bars": bars, "marked": marked, "words": words, "agree": agree}
        with tempfile.TemporaryDirectory() as d:
            write(os.path.join(d, "old", "pages.json"),
                  {"pages": [pg(100, 70, 100, 30), pg(100, 65, 100, 35), pg(0, 0, 0, 0, read=False)]})
            write(os.path.join(d, "new", "pages.json"),
                  {"pages": [pg(100, 20, 100, 75), pg(100, 30, 100, 70), pg(100, 25, 100, 72)]})
            res = S.rank(d)
            self.assertEqual(res["ranking"], ["new", "old"])
            self.assertIn("before old", res["reason"])
            self.assertEqual(res["totals"]["old"]["not_read"][0], 1)
            self.assertEqual(res["stability"]["stable_from"], 1)
            self.assertGreater(res["stability"]["boot_first"], 0.9)
            first = digest(os.path.join(d, "ranking.json"))
            S.rank(d)
            self.assertEqual(first, digest(os.path.join(d, "ranking.json")))


if __name__ == "__main__":
    unittest.main()
