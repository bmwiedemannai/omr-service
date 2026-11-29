#!/usr/bin/env python3
r"""Measure how well a reader gets the lyrics of the bench pages.

usage: bench/lyrics.py [--reader tesseract] [--root DIR] [--bands DIR] [CASE ...]

Reads bench/lyrics_cases.json (paths relative to ROOT, the directory that holds
omr-service, singakademie, ...). For each case the reader turns the page image and its
staff boxes into text lines per verse; the measure compares them with the hand-made
transcription. A full run (no case names) writes bench/results/lyrics-<reader>.json
and .md; these hold no times, host names or absolute paths, so a change in the numbers
shows as a diff. --bands DIR keeps the images given to the reader, for looking at.

The file has two halves that do not know each other's insides:

The measure (standard library only): truth_verses(), letters(), words(), lcs_pairs(),
score_verse(), measure().

  Truth    The `NAME = \lyricmode { ... }` blocks of a LilyPond file, one per verse, the
           verse number taken from `\set stanza = "N."`. Syllables joined by ` -- `
           become one word. See truth_verses() for what is covered.
  Reading  What a reader hands over (see READERS): for each verse number its text
           lines in page order, and the text lines it could not give to any verse.
           The lines of a verse are joined by line breaks before measuring.

  letters  Truth and reading of a verse are each reduced to their letters: Unicode NFC,
           lower case, everything that is not a letter dropped (spaces, hyphens,
           punctuation, digits). Matched are the letters of a longest common
           subsequence of the two strings. Share = matched / letters of the truth.
           Letters the reading has too many are not counted against it; their number
           is recorded as `read`.
  words    Truth and reading of a verse are each reduced to a sequence of words by the
           same rule: Unicode NFC, lower case; every hyphen or dash is deleted together
           with the white space around it (so `Tha-rau`, `See - le` and `ein-` at a
           line end followed by `an-der` on the next line become `tharau`, `seele`,
           `einander`); what remains is cut into the longest runs of letters and
           apostrophes, so white space, punctuation and digits all end a word
           (`Leben,mein` is two words); apostrophes are then deleted. Matched are the
           words of a longest common subsequence of the two sequences, two words being
           equal only if identical. Share = matched / words of the truth. So a lost
           word space (`diemir` for `die mir`) loses both words, a word with one wrong
           letter is lost, and a right word in the wrong verse or out of order is lost.
  overall  Sum of matched over the verses of the truth / sum of their truth counts. A
           verse the reader did not deliver counts with nothing matched; text given to
           a verse number the truth does not have matches nothing and is listed.
  unassigned  The number of text lines the reader produced but gave to no verse. Their
           text takes no part in the two measures.

The readers: READERS maps a name to a function `(root) -> (id, description lines,
read)`, and `read(case, bands_dir)` returns
`{"verses": {N: [line, ...]}, "unassigned": [line, ...], "detail": anything JSON}`.
Milestone 3 adds its reader there. The baseline is `tesseract`: stock Tesseract on a
fixed share of each staff box; what it does exactly is in baseline_description() and is
copied into the result file.
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import unicodedata

HERE = os.path.dirname(os.path.abspath(__file__))


# ---------------------------------------------------------------------------------------
# The measure
# ---------------------------------------------------------------------------------------

_HYPHENS = "-\u2010\u2011\u2012\u2013\u2014\u2015\u2212"
_APOSTROPHES = "'\u2019"
_JOIN = re.compile(r"\s*[" + re.escape(_HYPHENS) + r"]+\s*")
_LY_TOKEN = re.compile(r'"(?:[^"\\]|\\.)*"|%[^\n]*|\\[A-Za-z]+|\\.|[{}]|[^\s{}"%\\]+')


def _ly_tokens(text):
    """The tokens of LilyPond text: strings (still quoted), commands, braces, words.
    Comments are dropped."""
    return [t for t in _LY_TOKEN.findall(text) if not t.startswith("%")]


def truth_verses(ly_text):
    r"""{verse number: text} from the `\lyricmode { ... }` blocks of a LilyPond file.

    The text of a verse is its words separated by single spaces, a word being the
    syllables that ` -- ` joins, punctuation kept (`Änn -- chen von Tha -- rau ist,`
    gives `Ännchen von Tharau ist,`).

    Covers what the Singakademie song files use, and a little more: `\set stanza = "N."`
    (the first number in the string is the verse number), other `\set NAME = VALUE`,
    `%` comments, quoted syllables, extender lines `__`, skips `_` and `\skip DURATION`,
    a duration right after a syllable (`Änn4`), and `~` or `_` inside a syllable (two
    words on one note). A file with a single block may leave out the stanza number;
    it is verse 1.

    Raises ValueError rather than guess: on any other command, on nested braces, on a
    block without a stanza number when there are several, and on a verse number that
    occurs twice.
    """
    tokens = _ly_tokens(ly_text)
    blocks = []
    for i, t in enumerate(tokens):
        if t == "\\lyricmode" and tokens[i + 1:i + 2] == ["{"]:
            if "}" not in tokens[i + 2:]:
                raise ValueError("\\lyricmode block is not closed")
            body = tokens[i + 2:tokens.index("}", i + 2)]
            if "{" in body:
                raise ValueError("nested braces in \\lyricmode")
            blocks.append(_read_block(body))
    verses = {}
    for number, text in blocks:
        if number is None:
            if len(blocks) > 1:
                raise ValueError("\\lyricmode block without a stanza number")
            number = 1
        if number in verses:
            raise ValueError(f"stanza number {number} occurs twice")
        verses[number] = text
    return verses


def _read_block(tokens):
    """(stanza number or None, text) of one block's tokens."""
    number = None
    words = []              # each a list of syllables
    join = False            # the next syllable continues the last word
    i = 0
    while i < len(tokens):
        t = tokens[i]
        i += 1
        if t == "\\set":
            if i + 2 >= len(tokens) or tokens[i + 1] != "=":
                raise ValueError("\\set without NAME = VALUE")
            name, value = tokens[i], tokens[i + 2]
            i += 3
            if name == "stanza":
                m = re.search(r"\d+", value)
                if not m:
                    raise ValueError(f"stanza without a number: {value}")
                number = int(m.group())
        elif t == "\\skip":
            i += 1
        elif t.startswith("\\"):
            raise ValueError(f"command {t} in \\lyricmode is not covered")
        elif t == "--":
            if not words:
                raise ValueError("-- before the first syllable")
            join = True
        elif t in ("__", "_"):
            pass
        else:
            if t.startswith('"'):
                syllable = re.sub(r"\\(.)", r"\1", t[1:-1])
            else:
                syllable = re.sub(r"(?<=\D)\d+\.*$", "", t)
            parts = syllable.replace("~", " ").replace("_", " ").split()
            if not parts:
                continue
            if join:
                words[-1].append(parts[0])
            else:
                words.append([parts[0]])
            words.extend([p] for p in parts[1:])
            join = False
    if join:
        raise ValueError("-- after the last syllable")
    return number, " ".join("".join(w) for w in words)


def _fold(text):
    return unicodedata.normalize("NFC", text).lower()


def letters(text):
    """The letters of a text as one string: NFC, lower case, nothing but letters."""
    return "".join(c for c in _fold(text) if c.isalpha())


def words(text):
    """The words of a text as a list, by the rule in the module docstring: hyphens and
    the white space around them deleted, then the runs of letters and apostrophes,
    then the apostrophes deleted."""
    out, run = [], []
    for c in _JOIN.sub("", _fold(text)) + " ":
        if c.isalpha():
            run.append(c)
        elif c not in _APOSTROPHES and run:
            out.append("".join(run))
            run = []
    return out


def lcs_pairs(a, b):
    """Index pairs (i, j), rising in both, of one longest common subsequence of the
    sequences a and b. Among several of the same length it takes the one that matches
    as early in `a` as possible, so the result does not depend on anything but a and b."""
    n, m = len(a), len(b)
    best = [[0] * (m + 1) for _ in range(n + 1)]     # best[i][j]: LCS of a[i:], b[j:]
    for i in range(n - 1, -1, -1):
        row, below = best[i], best[i + 1]
        for j in range(m - 1, -1, -1):
            row[j] = below[j + 1] + 1 if a[i] == b[j] else max(below[j], row[j + 1])
    pairs = []
    i = j = 0
    while i < n and j < m:
        if a[i] == b[j]:
            pairs.append((i, j))
            i += 1
            j += 1
        elif best[i][j + 1] >= best[i + 1][j]:
            j += 1
        else:
            i += 1
    return pairs


def _percent(matched, truth):
    return round(100.0 * matched / truth, 1) if truth else None


def score_verse(truth_text, read_text):
    """Both measures for one verse:
    {"letters": {matched, truth, read, percent},
     "words": {matched, truth, read, percent, missed: [truth words not matched]}}"""
    tl, rl = letters(truth_text), letters(read_text)
    tw, rw = words(truth_text), words(read_text)
    nl = len(lcs_pairs(tl, rl))
    hit = {i for i, _ in lcs_pairs(tw, rw)}
    return {"letters": {"matched": nl, "truth": len(tl), "read": len(rl),
                        "percent": _percent(nl, len(tl))},
            "words": {"matched": len(hit), "truth": len(tw), "read": len(rw),
                      "percent": _percent(len(hit), len(tw)),
                      "missed": [w for i, w in enumerate(tw) if i not in hit]}}


def measure(truth, reading):
    """Compare a reading with the truth.

    truth: {verse number: text} as truth_verses() gives it.
    reading: {"verses": {verse number: [text line, ...]}, "unassigned": [text line, ...]}

    Returns {"verses": {"N": score_verse(...)} for the verses of the truth,
             "letters": {matched, truth, percent}, "words": {matched, truth, percent},
             "unassigned_lines": count, "verses_not_in_truth": [numbers]}.
    """
    read = {int(k): "\n".join(v) for k, v in reading.get("verses", {}).items()}
    out = {"verses": {}, "unassigned_lines": len(reading.get("unassigned", [])),
           "verses_not_in_truth": sorted(set(read) - set(truth))}
    for number in sorted(truth):
        out["verses"][str(number)] = score_verse(truth[number], read.get(number, ""))
    for kind in ("letters", "words"):
        matched = sum(v[kind]["matched"] for v in out["verses"].values())
        total = sum(v[kind]["truth"] for v in out["verses"].values())
        out[kind] = {"matched": matched, "truth": total, "percent": _percent(matched, total)}
    return out


# ---------------------------------------------------------------------------------------
# The baseline reader: stock Tesseract on a fixed share of each staff box
# ---------------------------------------------------------------------------------------

BAND_TOP = 0.23        # the band starts this share of the box height below the box top
BAND_BOTTOM = 0.69     # ... and ends at this share
BAND_SIDE = 0.10       # the band is this share of the box HEIGHT wider than the box, each side
STRETCH = (1, 99)      # grey percentiles that become black and white
SCALE = 1.5
PSM = "6"              # Tesseract page segmentation mode: one uniform block of text
OCR_THREADS = "2"      # OMP_THREAD_LIMIT; one Tesseract process at a time
STANZA = re.compile(r"^(.{0,3}?)(\d{1,2})\s*\.\s*")


def baseline_description():
    """What the baseline reader does, in words, built from the constants above."""
    return [
        "Page: the photo as it is, read as grey values (OpenCV, EXIF rotation applied). "
        "No deskewing, no dewarping, no removal of music ink.",
        "Staff boxes: taken from the case's staff position file as given (class 1 lines, "
        "`cx cy w h` as shares of the page), sorted top to bottom; each is one system.",
        f"Band: per system one rectangle, from {BAND_TOP * 100:.0f} % to "
        f"{BAND_BOTTOM * 100:.0f} % of the box height below the box top, and "
        f"{BAND_SIDE * 100:.0f} % of the box height wider than the box on each side (cut at "
        "the page edge). These shares were set by hand on the Ännchen "
        "page (two staves of about 17 % of the box each, four verse lines between them, "
        "less room below than above because the lower staff's notes reach higher); nothing "
        "is found per page.",
        f"Image: the grey values of the band are spread so that percentile {STRETCH[0]} "
        f"becomes black and percentile {STRETCH[1]} white, then it is enlarged {SCALE}x "
        "(bicubic) and handed over as PNG.",
        f"Tesseract: `tesseract stdin stdout -l LANGUAGE --psm {PSM} tsv` with the case's "
        f"language, the installed language model, OMP_THREAD_LIMIT={OCR_THREADS}, no other "
        "settings, no word list, no resolution given. The words of one TSV line joined by "
        "single spaces are one text line.",
        "Verses: a text line is a verse line if a number of one or two digits followed by a "
        "period begins within its first four characters; that start is cut off. The verse "
        "lines of a band, top to bottom, are verses 1, 2, 3, ... The number as read is "
        "recorded but not used; where it differs from the count the line is flagged "
        "`stanza_number`. Every other text line is unassigned.",
        "Confidence: the mean of Tesseract's word confidences is recorded for each line; "
        "nothing is corrected or dropped because of it.",
    ]


def read_boxes(path):
    """[(cx, cy, w, h)] of the class 1 lines of a staff position file, top to bottom."""
    boxes = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            p = line.split()
            if len(p) == 5 and p[0] == "1":
                boxes.append(tuple(float(v) for v in p[1:]))
    return sorted(boxes, key=lambda b: (b[1], b[0]))


def band_rect(box, width, height):
    """(x0, y0, x1, y1) in page pixels of the text band of one staff box."""
    cx, cy, w, h = box
    top, box_h = (cy - h / 2) * height, h * height
    x0 = max(0, int(round((cx - w / 2) * width - BAND_SIDE * box_h)))
    x1 = min(width, int(round((cx + w / 2) * width + BAND_SIDE * box_h)))
    y0 = max(0, int(round(top + BAND_TOP * box_h)))
    y1 = min(height, int(round(top + BAND_BOTTOM * box_h)))
    return x0, y0, x1, y1


def tsv_lines(tsv):
    """[{"text", "conf", "box": [x0, y0, x1, y1]}] from Tesseract's TSV, top to bottom.
    `conf` is the mean word confidence, rounded; the box is in the pixels of the image
    Tesseract was given."""
    found = {}
    for row in tsv.splitlines()[1:]:
        p = row.split("\t", 11)
        if len(p) < 12 or p[0] != "5" or not p[11].strip():
            continue
        x, y, w, h = (int(v) for v in p[6:10])
        line = found.setdefault(tuple(int(v) for v in p[1:5]), {"words": [], "conf": [],
                                                                 "box": [x, y, x + w, y + h]})
        line["words"].append(p[11].strip())
        line["conf"].append(float(p[10]))
        b = line["box"]
        line["box"] = [min(b[0], x), min(b[1], y), max(b[2], x + w), max(b[3], y + h)]
    lines = [{"text": " ".join(v["words"]), "conf": int(round(sum(v["conf"]) / len(v["conf"]))),
              "box": v["box"]} for _, v in sorted(found.items())]
    return sorted(lines, key=lambda v: (v["box"][1], v["box"][0], v["text"]))


def assign_verses(lines):
    """Give each line of one band `verse` (a number or None), `number_read` and `flags`,
    and cut the stanza number off the text of verse lines (kept as `raw`)."""
    count = 0
    for line in lines:
        m = STANZA.match(line["text"])
        line["raw"] = line["text"]
        line["flags"] = []
        if not m:
            line["verse"] = line["number_read"] = None
            continue
        count += 1
        line["verse"], line["number_read"] = count, int(m.group(2))
        line["text"] = line["text"][m.end():]
        if line["number_read"] != count:
            line["flags"].append("stanza_number")
    return lines


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def reader_tesseract(root):
    exe = os.environ.get("TESSERACT") or shutil.which("tesseract")
    if not exe:
        sys.exit("tesseract not found (set TESSERACT to the program)")
    env = dict(os.environ, OMP_THREAD_LIMIT=OCR_THREADS)

    def tess(*args, data=None):
        return subprocess.run([exe, *args], input=data, capture_output=True, env=env, check=True)

    banner = (tess("--version").stdout or tess("--version").stderr).decode()
    version = re.search(r"tesseract\s+v?(\S+)", banner).group(1)
    listing = tess("--list-langs").stdout.decode()
    data_dir = re.search(r'"([^"]+)"', listing)

    def read(case, bands_dir=None):
        import cv2                      # only this reader needs them
        import numpy as np
        cv2.setNumThreads(1)
        language = case.get("language", "deu")
        page = cv2.imread(os.path.join(root, case["image"]), cv2.IMREAD_GRAYSCALE)
        if page is None:
            raise OSError(f"cannot read {case['image']}")
        height, width = page.shape
        verses, unassigned, systems = {}, [], []
        for n, box in enumerate(read_boxes(os.path.join(root, case["staff_boxes"])), 1):
            x0, y0, x1, y1 = band_rect(box, width, height)
            band = page[y0:y1, x0:x1].astype(np.float64)
            lo, hi = np.percentile(band, STRETCH)
            if hi > lo:
                band = (band - lo) * (255.0 / (hi - lo))
            band = np.clip(np.rint(band), 0, 255).astype(np.uint8)
            band = cv2.resize(band, None, fx=SCALE, fy=SCALE, interpolation=cv2.INTER_CUBIC)
            ok, png = cv2.imencode(".png", band)
            if not ok:
                raise OSError("cannot encode a band as PNG")
            if bands_dir:
                with open(os.path.join(bands_dir, f"{case['name']}-system{n}.png"), "wb") as f:
                    f.write(png.tobytes())
            tsv = tess("stdin", "stdout", "-l", language, "--psm", PSM, "tsv",
                       data=png.tobytes()).stdout.decode("utf-8")
            lines = assign_verses(tsv_lines(tsv))
            for line in lines:
                b = line["box"]                      # back to page pixels
                line["box"] = [x0 + int(round(b[0] / SCALE)), y0 + int(round(b[1] / SCALE)),
                               x0 + int(round(b[2] / SCALE)), y0 + int(round(b[3] / SCALE))]
                if line["verse"] is None:
                    unassigned.append(line["text"])
                else:
                    verses.setdefault(line["verse"], []).append(line["text"])
            systems.append({"system": n, "band": [x0, y0, x1, y1], "lines": lines})
        detail = {"systems": systems, "language": language}
        if data_dir:
            model = os.path.join(data_dir.group(1), language + ".traineddata")
            if os.path.exists(model):
                detail["traineddata_sha256"] = _sha256(model)
        return {"verses": verses, "unassigned": unassigned, "detail": detail}

    return f"tesseract-{version}", baseline_description(), read


READERS = {"tesseract": reader_tesseract}


# ---------------------------------------------------------------------------------------
# The bench
# ---------------------------------------------------------------------------------------

def run_case(case, root, read, bands_dir=None):
    """One case: {"name", "inputs": {file kind: sha256}, "measure", "reading"}."""
    with open(os.path.join(root, case["truth"]), encoding="utf-8") as f:
        truth = truth_verses(f.read())
    reading = read(case, bands_dir)
    return {"name": case["name"],
            "inputs": {k: {"path": case[k], "sha256": _sha256(os.path.join(root, case[k]))}
                       for k in ("image", "staff_boxes", "truth")},
            "measure": measure(truth, reading),
            "reading": {"verses": {str(k): v for k, v in sorted(reading["verses"].items())},
                        "unassigned": reading["unassigned"],
                        "detail": reading.get("detail")}}


def _share(s):
    return f"{s['matched']} of {s['truth']} ({s['percent']} %)"


def markdown(reader, description, results):
    lines = [f"# Lyrics bench: {reader}", "",
             "The lyrics as read, against the hand-made transcription. Letters: share of the",
             "truth's letters found in order in the reading of the same verse (case, spaces,",
             "hyphens, punctuation ignored). Words: share of the truth's words that stand as",
             "separate words, in order, in the reading of the same verse (syllables joined at",
             "hyphens; a lost word space or one wrong letter loses the word). The exact rules",
             "are at the top of `bench/lyrics.py`.", "",
             "| case | verse | letters right | words right | letters read |",
             "|---|---|---|---|---|"]
    for r in results:
        m = r["measure"]
        for number, v in sorted(m["verses"].items(), key=lambda kv: int(kv[0])):
            lines.append(f"| {r['name']} | {number} | {_share(v['letters'])} | "
                         f"{_share(v['words'])} | {v['letters']['read']} |")
        lines.append(f"| {r['name']} | **all** | **{_share(m['letters'])}** | "
                     f"**{_share(m['words'])}** | "
                     f"{sum(v['letters']['read'] for v in m['verses'].values())} |")
    lines.append("")
    for r in results:
        extra = r["measure"]["verses_not_in_truth"]
        lines.append(f"{r['name']}: {r['measure']['unassigned_lines']} text lines given to no "
                     "verse" + (f"; verses the truth does not have: {extra}" if extra else "")
                     + ".")
    lines += ["", "## What this reader does", ""]
    lines += [f"- {d}" for d in description]
    for r in results:
        lines += ["", f"## {r['name']}: truth words not read", ""]
        for number, v in sorted(r["measure"]["verses"].items(), key=lambda kv: int(kv[0])):
            missed = v["words"]["missed"]
            lines.append(f"- verse {number}: {' '.join(missed) if missed else '(none)'}")
        systems = (r["reading"].get("detail") or {}).get("systems")
        if not systems:
            continue
        lines += ["", f"## {r['name']}: the lines as read", "",
                  "Verse as assigned (`-` = to no verse), Tesseract's mean word confidence, "
                  "flags, text.", ""]
        for s in systems:
            lines.append(f"System {s['system']}, band {s['band']}:")
            lines.append("")
            for ln in s["lines"]:
                verse = "-" if ln["verse"] is None else ln["verse"]
                flags = (" " + ",".join(ln["flags"])) if ln["flags"] else ""
                lines.append(f"    {verse}  {ln['conf']:3d}{flags}  {ln['raw']}")
            lines.append("")
        while lines[-1] == "":
            lines.pop()
    return "\n".join(lines) + "\n"


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("cases", nargs="*", help="case names (default: all, and record)")
    ap.add_argument("--reader", default="tesseract", choices=sorted(READERS))
    ap.add_argument("--root", default=os.path.dirname(os.path.dirname(HERE)),
                    help="the directory that holds the test material")
    ap.add_argument("--bands", metavar="DIR", help="keep the band images there")
    a = ap.parse_args()
    root = os.path.abspath(a.root)
    with open(os.path.join(HERE, "lyrics_cases.json"), encoding="utf-8") as f:
        cases = sorted(json.load(f)["cases"], key=lambda c: c["name"])
    if a.cases:
        unknown = set(a.cases) - {c["name"] for c in cases}
        if unknown:
            sys.exit(f"unknown case(s): {', '.join(sorted(unknown))}")
        cases = [c for c in cases if c["name"] in a.cases]
    if a.bands:
        os.makedirs(a.bands, exist_ok=True)
    reader, description, read = READERS[a.reader](root)
    results = [run_case(c, root, read, a.bands) for c in cases]
    text = markdown(reader, description, results)
    if not a.cases:                 # only a full run replaces the recorded numbers
        os.makedirs(os.path.join(HERE, "results"), exist_ok=True)
        base = os.path.join(HERE, "results", f"lyrics-{reader}")
        with open(base + ".json", "w", encoding="utf-8") as f:
            json.dump({"reader": reader, "reader_does": description, "results": results}, f,
                      indent=1, sort_keys=True, ensure_ascii=False)
            f.write("\n")
        with open(base + ".md", "w", encoding="utf-8") as f:
            f.write(text)
        print(f"wrote {base}.md and .json", file=sys.stderr)
    sys.stdout.write(text)


if __name__ == "__main__":
    main()
