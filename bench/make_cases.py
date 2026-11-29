#!/usr/bin/env python3
"""Make what the bench cases need besides the material that lies next to this repository.

usage: bench/make_cases.py [--root DIR] [--force] [CASE ...]   the generated images
       bench/make_cases.py --pixels [CASE ...]                 their "pixels" values
       bench/make_cases.py --truth                             the truth files of the
                                                               synthetic-corpus cases
       bench/make_cases.py --pick                              what the page choice gives

Images: a case with "make" in bench/cases.json gets its page from another image,
degraded like a phone photo or like a poor scan. The result goes to bench/out/data/
(outside git) and is the same on every run: the noise comes from a generator seeded with
the case's "seed" text, and "pixels" (a SHA-256 over the pixel values) is checked, so
that an OpenCV build that renders differently is noticed and not taken for a change in
the engine. Needs OpenCV and numpy: run it with ROOT/work/venv/bin/python.

Truth: the synthetic corpus (ROOT/work/synth, made by
partitur/BWV248/gemeinfrei/scripts/synth_corpus.py and synth_random.py) keeps for every
page the LilyPond source and a row of labels with its notes, but no notation file. For
the pages named in cases.json ("labels" in the truth) --truth writes the notes of that
row as MusicXML to bench/truth/ (in git: the corpus is trimmed from time to time).

photo() and scan() are taken from sheetscan/bench/degrade.py (AGPL-3.0-or-later, as is
this repository) with the output location removed; the seeds follow its scheme
(CRC-32 of "<kind>/<page>"), so the corpus's own photo pages come out the same.
"""
import argparse
import hashlib
import json
import math
import os
import sys
import zlib
from fractions import Fraction

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
DESK = (96, 112, 128)        # wooden desk, BGR


def load_cases():
    with open(os.path.join(HERE, "cases.json"), encoding="utf-8") as f:
        return json.load(f)["cases"]


def resolve(root, path):
    """A path of cases.json: "./x" lies in the bench directory, anything else under the
    music root."""
    return os.path.join(HERE, path[2:]) if path.startswith("./") else os.path.join(root, path)


# ---- images ------------------------------------------------------------------------

def _cv():
    try:
        import cv2
        import numpy as np
    except ImportError as e:
        sys.exit(f"bench/make_cases.py needs OpenCV and numpy ({e}); "
                 "run it with ROOT/work/venv/bin/python")
    return cv2, np


def jpeg(img, quality):
    cv2, _ = _cv()
    return cv2.imdecode(cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, quality])[1],
                        cv2.IMREAD_COLOR)


def photo(img, rng):
    """Paper on a desk shot at an angle: perspective, rotation, uneven light with a
    shadow, soft focus, sensor noise, JPEG artefacts."""
    cv2, np = _cv()
    h, w = img.shape[:2]
    pad = int(0.06 * w)
    desk = np.full((h + 2 * pad, w + 2 * pad, 3), DESK, np.uint8)
    desk[pad:pad + h, pad:pad + w] = img
    H, W = desk.shape[:2]
    corners = np.float32([[0, 0], [W, 0], [W, H], [0, H]])
    moved = (corners + rng.uniform(-0.035, 0.035, (4, 2)) * [W, H]).astype(np.float32)
    out = cv2.warpPerspective(desk, cv2.getPerspectiveTransform(corners, moved), (W, H),
                              borderValue=DESK)
    turn = cv2.getRotationMatrix2D((W / 2, H / 2), rng.uniform(-3, 3), 0.97)
    out = cv2.warpAffine(out, turn, (W, H), borderValue=DESK)
    # light falls off towards one corner, and a soft shadow crosses the page
    yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
    angle = rng.uniform(0, 2 * np.pi)
    ramp = ((xx / W - 0.5) * np.cos(angle) + (yy / H - 0.5) * np.sin(angle)) * 0.5 + 0.8
    cx, cy = rng.uniform(0.2, 0.8) * W, rng.uniform(0.2, 0.8) * H
    shadow = 1 - 0.25 * np.exp(-(((xx - cx) / (0.35 * W)) ** 2 + ((yy - cy) / (0.2 * H)) ** 2))
    out = out.astype(np.float32) * (ramp * shadow)[..., None]
    out = cv2.GaussianBlur(out, (0, 0), 1.1) + rng.normal(0, 5, out.shape)
    return jpeg(np.clip(out, 0, 255).astype(np.uint8), 62)


def scan(img, rng):
    """Flatbed or copier: slightly crooked, 150 dpi grey, noise, harsh contrast."""
    cv2, np = _cv()
    h, w = img.shape[:2]
    out = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    turn = cv2.getRotationMatrix2D((w / 2, h / 2), rng.uniform(-1.5, 1.5), 1)
    out = cv2.warpAffine(out, turn, (w, h), borderValue=255)
    out = cv2.resize(out, None, fx=0.75, fy=0.75, interpolation=cv2.INTER_AREA)  # 200 -> 150 dpi
    out = cv2.GaussianBlur(out, (0, 0), 0.6).astype(np.float32) + rng.normal(0, 8, out.shape)
    out = np.clip((out - 128) * 1.6 + 128, 0, 255).astype(np.uint8)              # copier contrast
    return jpeg(cv2.cvtColor(out, cv2.COLOR_GRAY2BGR), 70)


DEGRADE = {"photo": photo, "scan": scan}


def pixels(img):
    return hashlib.sha256(repr(img.shape).encode() + img.tobytes()).hexdigest()


def degraded(case, root):
    cv2, np = _cv()
    recipe = case["make"]
    src = resolve(root, recipe["from"])
    img = cv2.imread(src)
    if img is None:
        sys.exit(f"{case['name']}: cannot read {src}")
    cv2.setNumThreads(1)
    rng = np.random.default_rng(zlib.crc32(recipe["seed"].encode()))
    return DEGRADE[recipe["degrade"]](img, rng)


def make_image(case, root, force=False):
    """Create the image of a case with "make" unless it is there; one that is there is
    checked against "pixels" where OpenCV is at hand. Returns its path."""
    recipe = case["make"]
    out = resolve(root, case["images"][0])
    if not out.startswith(os.path.join(HERE, "out", "data") + os.sep):
        sys.exit(f"{case['name']}: a generated image belongs in ./out/data/, not {case['images'][0]}")
    if os.path.exists(out) and not force:
        try:
            import cv2
        except ImportError:
            return out                    # cannot look inside; take it as it is
        there = cv2.imread(out)
        if there is None or pixels(there) != recipe.get("pixels"):
            sys.exit(f"{case['name']}: {case['images'][0]} is not the image cases.json "
                     "describes (an older recipe?); make it again with "
                     f"bench/make_cases.py --force {case['name']}")
        return out
    cv2, _ = _cv()
    img = degraded(case, root)
    if pixels(img) != recipe.get("pixels"):
        sys.exit(f"{case['name']}: the generated image differs from the recorded one "
                 f"(pixels {pixels(img)}; cases.json has {recipe.get('pixels')}). Another "
                 "OpenCV build or a changed source page: results would not be comparable "
                 "with the recorded ones. Nothing written (--pixels prints the new values).")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    cv2.imwrite(out, img)
    return out


# ---- truth from the labels of the synthetic corpus -----------------------------------

CLEFS = {"treble": ("G", 2, 0), "bass": ("F", 4, 0), "treble_8": ("G", 2, -1),
         "soprano": ("C", 1, 0), "alto": ("C", 3, 0), "tenor": ("C", 4, 0)}
LETTERS = "CDEFGAB"
SHARP = [("C", 0), ("C", 1), ("D", 0), ("D", 1), ("E", 0), ("F", 0),
         ("F", 1), ("G", 0), ("G", 1), ("A", 0), ("A", 1), ("B", 0)]
FLAT = [("C", 0), ("D", -1), ("D", 0), ("E", -1), ("E", 0), ("F", 0),
        ("G", -1), ("G", 0), ("A", -1), ("A", 0), ("B", -1), ("B", 0)]
TYPES = {Fraction(4): "whole", Fraction(2): "half", Fraction(1): "quarter",
         Fraction(1, 2): "eighth", Fraction(1, 4): "16th", Fraction(1, 8): "32nd"}


def label_voices(row):
    """A label row as [[voice, ...] per staff], a voice being a list of
    (bar index, onset, [(step, alter, octave), ...], duration, tied on) with rests left
    out, and the clef names per staff. Onsets and durations in quarters."""
    if row["kind"] == "system":
        # real bars of BWV 248: MIDI pitches, spelled as the generator does
        table = FLAT if row["key"] < 0 else SHARP
        index = {b: i for i, b in enumerate(row["bars"])}
        voice = [(index[e["bar"]], Fraction(e["on"]),
                  [table[e["midi"] % 12] + (e["midi"] // 12 - 1,)], Fraction(e["dur"]), e["tie"])
                 for e in row["events"] if e["midi"] is not None]
        return [[voice]], [row["clef"].strip('"')]
    if row["kind"] != "random":
        raise ValueError(f"{row['id']}: no truth from a page of kind {row['kind']}")
    voices = {}
    for name, events in row["voices"].items():
        out, bar, t = [], 0, Fraction(0)
        for e in events:
            if e["bar"] != bar:
                bar, t = e["bar"], Fraction(0)
            dur = Fraction(e["dur"])
            if e["pitches"]:
                out.append((bar, t, [(LETTERS[s % 7], a, s // 7) for s, a in e["pitches"]],
                            dur, e.get("tie", False)))
            t += dur
        voices[name] = out
    if row["texture"] == "piano":
        return ([[voices[n] for n in ("rh", "rh2") if n in voices], [voices["lh"]]],
                ["treble", "bass"])
    return [[voices[n] for n in ("v", "up", "down") if n in voices]], [row["clef"]]


def _note(pitch, dur, div, voice, staff, chord, tie_stop, tie_start):
    x = "<note>" + ("<chord/>" if chord else "")
    if pitch is None:
        x += "<rest/>"
    else:
        step, alter, octave = pitch
        x += (f"<pitch><step>{step}</step>" + (f"<alter>{alter}</alter>" if alter else "")
              + f"<octave>{octave}</octave></pitch>")
    x += f"<duration>{dur * div}</duration>"
    x += '<tie type="stop"/>' * tie_stop + '<tie type="start"/>' * tie_start
    x += f"<voice>{voice}</voice>"
    for base, dots in ((dur, 0), (dur * Fraction(2, 3), 1)):
        if base in TYPES:
            x += f"<type>{TYPES[base]}</type>" + "<dot/>" * dots
    return x + f"<staff>{staff}</staff></note>"


def truth_musicxml(row):
    """The notes of a label row as a MusicXML file (text): one part, the staves and
    voices of the page. LilyPond ties a note to the next one of its voice when that has
    the same pitch, and draws nothing otherwise; so does this. Grace notes are not in
    the labels and not here (the comparison leaves them out of a reading too)."""
    staves, clefs = label_voices(row)
    beats, unit = row["time"].split("/")
    barlen = Fraction(4 * int(beats), int(unit))
    nbars = len(row["bars"]) if isinstance(row["bars"], list) else row["bars"]
    div = math.lcm(*(x.denominator for st in staves for v in st for _b, on, _p, d, _t in v
                     for x in (on, d)), 1)
    attrs = (f"<attributes><divisions>{div}</divisions>"
             f"<key><fifths>{row['key']}</fifths>"
             f"<mode>{'minor' if row.get('minor') else 'major'}</mode></key>"
             f"<time><beats>{beats}</beats><beat-type>{unit}</beat-type></time>"
             f"<staves>{len(staves)}</staves>")
    for i, name in enumerate(clefs):
        sign, line, octave = CLEFS[name]
        attrs += (f'<clef number="{i + 1}"><sign>{sign}</sign><line>{line}</line>'
                  + (f"<clef-octave-change>{octave}</clef-octave-change>" if octave else "")
                  + "</clef>")
    attrs += "</attributes>"
    lines = ['<?xml version="1.0" encoding="UTF-8"?>',
             '<score-partwise version="4.0">',
             f" <work><work-title>{row['id']}</work-title></work>",
             ' <part-list><score-part id="P1"><part-name></part-name></score-part></part-list>',
             ' <part id="P1">']

    def tied_on(voice):
        """Per note of the voice: the pitches a tie carries to the next note."""
        out = [()] * len(voice)
        for i, ((b, on, pitches, dur, tie), (b2, on2, pitches2, *_)) in enumerate(zip(voice, voice[1:])):
            follows = (b2, on2) == (b, on + dur) or (b2, on2, on + dur) == (b + 1, 0, barlen)
            if tie and follows:
                out[i] = [p for p in pitches if p in pitches2]
        return out
    ties = [[tied_on(v) for v in staff] for staff in staves]
    for bar in range(nbars):
        body, back = attrs if bar == 0 else "", 0
        for si, staff in enumerate(staves):
            for vi, voice in enumerate(staff):
                number = 1 + vi + sum(len(s) for s in staves[:si])
                if back:
                    body += f"<backup><duration>{back * div}</duration></backup>"
                t = Fraction(0)
                for i, (b, on, pitches, dur, _tie) in enumerate(voice):
                    if b != bar:
                        continue
                    if on < t:
                        raise ValueError(f"{row['id']}: notes overlap in bar {bar + 1}")
                    if on > t:
                        body += _note(None, on - t, div, number, si + 1, False, 0, 0)
                    for k, p in enumerate(pitches):
                        body += _note(p, dur, div, number, si + 1, k > 0,
                                      i > 0 and p in ties[si][vi][i - 1], p in ties[si][vi][i])
                    t = on + dur
                if t > barlen:
                    raise ValueError(f"{row['id']}: bar {bar + 1} is too long")
                if t < barlen:
                    body += _note(None, barlen - t, div, number, si + 1, False, 0, 0)
                back = barlen
        lines.append(f'  <measure number="{bar + 1}">{body}</measure>')
    return "\n".join(lines + [" </part>", "</score-partwise>"]) + "\n"


def label_rows(path):
    """{id: row} of a labels file; an id that occurs twice with different content is
    left out (the corpus has a few such rows from repeated runs)."""
    rows, twice = {}, set()
    with open(path, encoding="utf-8") as f:
        for line in f:
            row = json.loads(line)
            if rows.setdefault(row["id"], row) != row:
                twice.add(row["id"])
    return {k: v for k, v in rows.items() if k not in twice}


def write_truth(cases, root):
    done = set()
    for c in cases:
        t = c.get("truth", {})
        if "labels" not in t or t["file"] in done:
            continue
        done.add(t["file"])
        path, ident = t["labels"]
        row = label_rows(resolve(root, path)).get(ident)
        if row is None:
            sys.exit(f"{c['name']}: no single row {ident} in {path}")
        out = resolve(root, t["file"])
        os.makedirs(os.path.dirname(out), exist_ok=True)
        with open(out, "w", encoding="utf-8") as f:
            f.write(truth_musicxml(row))
        print(f"wrote {os.path.relpath(out, HERE)}")


# ---- which pages of the synthetic corpus -------------------------------------------

def pick(rows, has_file):
    """The pages of the synthetic corpus the bench uses, as [(what, image path under the
    corpus directory, label id)]. Candidates are the lines of 4 to 6 bars as long as a
    printed system, in treble or bass clef or for piano, with at most four accidentals
    in the key and without tuplets; of these the first in the order of their ids:
      a soprano line of BWV 248 that also exists in the old engraving style, and that
      old-style page; a bass line of BWV 248; and of the random pages one with a single
      voice, one with two voices on a staff, one for piano with two voices in the right
      hand.
    rows: {id: row}; has_file(path under the corpus directory) -> bool."""
    def image(row):
        return row["png"].split("work/synth/")[-1]

    def old_style(row):
        d, base = os.path.split(image(row))
        return os.path.join(d + "-hist", base[:-4] + "-h.png")

    def bars(row):
        return len(row["bars"]) if isinstance(row["bars"], list) else row["bars"]

    def candidate(row):
        if row["kind"] == "system":
            ok = row["clef"].strip('"') in ("treble", "bass")
        elif row["kind"] == "random":
            ok = (row["system"] and row["clef"] in ("treble", "bass", "piano")
                  and not any("tuplet" in e for v in row["voices"].values() for e in v))
        else:
            return False
        return ok and 4 <= bars(row) <= 6 and abs(row["key"]) <= 4 and has_file(image(row))

    def first(test):
        return next(rows[i] for i in sorted(rows) if candidate(rows[i]) and test(rows[i]))
    sop = first(lambda r: r["kind"] == "system" and r["voice"] == "S" and has_file(old_style(r)))
    bass = first(lambda r: r["kind"] == "system" and r["voice"] == "B")
    out = [("soprano line", image(sop), sop["id"]),
           ("soprano line, old style", old_style(sop), sop["id"]),
           ("bass line", image(bass), bass["id"])]
    for what, test in (("random, one voice", lambda r: r.get("texture") == "mono"),
                       ("random, two voices", lambda r: r.get("texture") == "duet"),
                       ("random, piano", lambda r: "rh2" in r.get("voices", ()))):
        row = first(lambda r: r["kind"] == "random" and test(r))
        out.append((what, image(row), row["id"]))
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("cases", nargs="*", help="case names (default: all with \"make\")")
    ap.add_argument("--root", default=ROOT, help="the directory that holds the test material")
    ap.add_argument("--force", action="store_true", help="make the images again")
    ap.add_argument("--truth", action="store_true",
                    help="write bench/truth/ from the labels of the synthetic corpus")
    ap.add_argument("--pick", action="store_true",
                    help="print the pages the choice rule gives (compare with cases.json)")
    ap.add_argument("--pixels", action="store_true",
                    help="print the \"pixels\" value of each generated image, write nothing")
    a = ap.parse_args()
    root = os.path.abspath(a.root)
    cases = load_cases()
    if a.pick:
        synth = os.path.join(root, "work", "synth")
        rows = label_rows(os.path.join(synth, "labels-clean.jsonl"))
        for what, image, ident in pick(rows, lambda p: os.path.exists(os.path.join(synth, p))):
            print(f"{what}: work/synth/{image}  labels {ident}")
        return
    if a.truth:
        write_truth(cases, root)
        return
    unknown = set(a.cases) - {c["name"] for c in cases if "make" in c}
    if unknown:
        sys.exit(f"no generated case(s): {', '.join(sorted(unknown))}")
    for c in cases:
        if "make" not in c or (a.cases and c["name"] not in a.cases):
            continue
        if a.pixels:
            print(c["name"], pixels(degraded(c, root)))
        else:
            print(os.path.relpath(make_image(c, root, a.force), HERE))


if __name__ == "__main__":
    main()
