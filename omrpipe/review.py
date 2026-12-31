"""review: the double-check list, the provenance record and the result archive.

usage: omrpipe review --job DIR      writes DIR/out/review.json and provenance.json
       omrpipe pack --job DIR        writes DIR/out/result.zip

As long as a bar has one reading and no check, it is listed as unverified: the list
says what is not known, it does not hide it. Risks are null until a checker or a
second reading gives a number. Where the readers of the vote had their word (out/reader.json
of the farm's e11-reader), the bar says that instead: "vote.readers_agree" where the vote
took the reading (two or more further readers have its notes and no check speaks against
it), "vote.readers_open" where it did not; why not stands next to it (reader.*).

Everything written here depends only on the inputs, the options and the engine
versions: no times, no host names, no absolute paths, sorted keys.
"""
import hashlib
import json
import math
import os
import re
import time
import zipfile
from collections import Counter, defaultdict
from fractions import Fraction

from . import VERSION, musicxml
from . import risk as risk_model
from . import fix, ledger_ink, support
from .adapt import hard_print
from .assemble import CLOSING
from .layout import Layout

PIECE = re.compile(r"piece-\d+\.(musicxml|ly|pdf)")
QUIET = ("vote.unverified", "vote.single_reading", "e11.unsure", "vote.two_readers_agree",
         "vote.readers_agree", "vote.readers_open", "vote.strong")     # no crop for these alone
SIGN_RISK = {1: 0.1, 2: 0.3, 3: 0.6}    # without a risk model: an order by the number of signs
STAFF_MISSING = 0.9                    # a staff only the map reader's finder sees
# pages whose bars are not in the score at all (R2): no reading (homr crashed), or not used
# and without a bar count, so not even placeholders; listed with the staff_missing risk (a
# page item: the bar counts and the marked share do not change)
PAGE_LOST = {"engine.failed", "layout.bars_unknown"}
STAFF_EXTRA = 0.05                     # a staff of the reading the finder does not see: listed,
                                       # not marked (the finder misses staffs of rests only)
DISAGREE = 0.5                         # two readers or takes differ and the model has no weight for it
CLEF_INSIDE_RISK = 0.35                # a clef change inside the line may be missed: 13 of 36 such bars with
                                       # a truth were wrong, 44 more have none (printed scores, 29 Dec 2026)
CLEF_RISK = 0.5                        # the clef read is not the clef the manifest gives the part
# The vote confirms a bar and at least STRONG_VOTE of its four further readers have homr's
# notes: the bar is not marked on the doubt of homr itself or of one reader alone (OWN_DOUBT, of
# the signs the model weighs); its risk is VOTE_CAP at most. On the seven truth sets of the vote
# (26 Dec 2026, the farm's rule) such bars are wrong in 5 of 5,954 cases (0.08 %; with two
# readers 6 of 533), far below the mark. Signs that the readers share with homr or cannot
# see keep their weight: a bar that does not fill its metre (missed dots, a breve read as a
# whole note are the wrong bars every reader agrees on), the checker, a second engine or
# take that differs, the clef, and the variant stage's readings that differ (not counted
# on a truth set yet). Every staff of the bar that has notes must have the vote's word.
STRONG_VOTE = 3
VOTE_CAP = 0.05
OWN_DOUBT = ("homr.", "reader.", "asm.", "second.agrees", "rvx.agrees")
MARK_RISK = risk_model.MARK_RISK       # from this risk on a bar is marked for review
BARLINE_SURE = 0.55                    # below it a double barline or repeat is doubted (the bench has
                                       # one wrong one at 0.48 and right ones from 0.63)
RETAKE_SHARE, RETAKE_BARS = 0.4, 8     # suggest another photo where this share of a page is doubted
NOT_READ = ["lyrics", "chord symbols", "tablature", "percussion notation", "handwriting"]
RESULT_FILES = ["score.musicxml", "score.ly", "score.pdf", "voices.ly", "voices.pdf",
                "review.json", "provenance.json", "score.json"]


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def _load(path, default=None):
    if not os.path.exists(path):
        return default
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _dump(obj, path):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, indent=1, sort_keys=True, ensure_ascii=False)
        f.write("\n")


PDF_ID = re.compile(rb"/ID\s*\[\s*<([0-9A-Fa-f]{32})>\s*<([0-9A-Fa-f]{32})>\s*\]")


def normalize_pdf(path):
    """Ghostscript derives the PDF's /ID from the output path among other things, so
    the same score engraved in another directory differs in those 32 bytes. Replace
    the ID by a hash of the rest of the file (same length, so no offset moves)."""
    with open(path, "rb") as f:
        data = f.read()
    m = PDF_ID.search(data)
    if not m:
        return False
    blank = data[:m.start(1)] + b"0" * 32 + data[m.end(1):m.start(2)] + b"0" * 32 + data[m.end(2):]
    new = hashlib.md5(blank).hexdigest().upper().encode()
    data = data[:m.start(1)] + new + data[m.end(1):m.start(2)] + new + data[m.end(2):]
    tmp = path + ".tmp"
    with open(tmp, "wb") as f:
        f.write(data)
    os.replace(tmp, path)
    return True


def _heads(notes, known, row):
    """{"heads": [{"x", "y", "name", "voice"}], "ring": radius}: where the notes of the bar
    were read on the page (pixels of the page image) and how large a notehead is there, so
    that the browser can ring them on the crop; {} where the reading has no places. voice:
    1 for the upper voice of the staff, 2 for the next one (by the reading's voice ids)."""
    voices = sorted({(n.staff, len(n.voice), n.voice) for n in notes})
    heads = sorted({(n.pos[0], n.pos[1], known.get(n.midi) or musicxml.pitch_name(n.midi),
                     1 + [v for v in voices if v[0] == n.staff].index((n.staff, len(n.voice), n.voice)))
                    for n in notes if n.pos})
    if not heads:
        return {}
    return {"heads": [{"x": x, "y": y, "name": name, "voice": voice} for x, y, name, voice in heads],
            "ring": row.get("space") or 12}


CLEF_NOTE = {"G": 32, "F": 24, "C": 28}     # the note a clef names (G4, F3, C4) as 7 * octave + step, C = 0
SEMITONE = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}


def _bottom_line(clef):
    """The note on the bottom line of a staff with this clef ('G2', 'F4', 'G2-8' as
    musicxml._clef writes them), as 7 * octave + step; None for a clef that has no lines."""
    m = re.fullmatch(r"([GFC])([1-5])([+-]\d+)?", clef or "")
    if not m:
        return None
    return CLEF_NOTE[m[1]] - 2 * (int(m[2]) - 1) + (7 * int(m[3]) // 8 if m[3] else 0)


def _staff_at(lay, system, staff, x):
    """(y of the top line, y of the bottom line) of a staff at x, from the lines the reader
    found (they bend on a photo); None where the layout has no such staff."""
    try:
        lines = lay.systems[system]["staffs"][staff]["lines"]
    except (AttributeError, IndexError, KeyError, TypeError):
        return None
    ys = []
    for line in lines:
        pts = sorted((px, py) for px, py in line)
        if not pts:
            return None
        if x <= pts[0][0] or len(pts) == 1:
            ys.append(pts[0][1])
            continue
        if x >= pts[-1][0]:
            ys.append(pts[-1][1])
            continue
        k = next(i for i in range(1, len(pts)) if pts[i][0] >= x)
        (xa, ya), (xb, yb) = pts[k - 1], pts[k]
        ys.append(ya + (yb - ya) * (x - xa) / (xb - xa) if xb > xa else ya)
    return (min(ys), max(ys)) if len(ys) >= 2 else None


def _offer_heads(text, notes, clef, lines_at):
    """[{"x", "y", "name"}]: where the notes of a suggested line would stand on the page,
    for the notes the reading does not have at that time (pixels of the page image), so that
    the browser can ring them on the crop next to the notes that were read. x is that of the
    reading's notes at the same time (or lies between its neighbours), y follows from the
    clef and the staff's lines there: a place worked out, not one that was seen. [] where it
    cannot be said (no places in the reading, an unknown clef, no layout)."""
    bottom = _bottom_line(clef)
    xs = {}
    for n in notes:
        if n.pos and not n.grace:
            xs.setdefault(n.onset, []).append(n.pos[0])
    if bottom is None or not xs:
        return []
    known = sorted((t, sum(v) / len(v)) for t, v in xs.items())
    have = {(n.onset, n.midi) for n in notes}

    def x_at(t):
        before = [k for k in known if k[0] <= t]
        after = [k for k in known if k[0] > t]
        if not after or before and before[-1][0] == t:
            return before[-1][1]
        if not before:
            return after[0][1]
        (t0, x0), (t1, x1) = before[-1], after[0]
        return x0 + float((t - t0) / (t1 - t0)) * (x1 - x0)
    try:
        voices = fix.parse(text)
    except ValueError:
        return []
    out = set()
    for voice in voices:
        t = Fraction(0)
        for pitches, dur, _tied in voice:
            for step, alter, octave in pitches if isinstance(pitches, list) else []:
                if (t, 12 * (octave + 1) + SEMITONE[step] + alter) in have:
                    continue
                x = x_at(t)
                lines = lines_at(x)
                if not lines:
                    return []
                top, low = lines
                y = low - (7 * octave + "CDEFGAB".index(step) - bottom) * (low - top) / 8
                out.add((round(x), round(y), step + "#" * alter + "b" * -alter + str(octave)))
            t += dur
    return [{"x": x, "y": y, "name": name} for x, y, name in sorted(out)]


def _crops(job_dir, job, items, margin=24):
    """Cut the place of every item that has more to say than "unverified" out of its
    page image: out/review/<id>.png. Returns the number written (0 without Pillow)."""
    try:
        from PIL import Image
    except ImportError:
        return 0
    images = {(p["page"], t["take"]): t["image"] for p in job["pages"] for t in p.get("takes", [])}
    out = os.path.join(job_dir, "out", "review")
    opened, n = {}, 0
    for item in items:
        if not item.get("bbox") or all(r["code"] in QUIET for r in item["reasons"]):
            continue
        key = (item.get("page"), item.get("take"))
        path = os.path.join(job_dir, images.get(key, ""))
        if key not in images or not os.path.exists(path):
            continue
        if key not in opened:
            opened[key] = Image.open(path)
        im = opened[key]
        x0, y0, x1, y1 = item["bbox"]
        box = (max(0, x0 - margin), max(0, y0 - margin), min(im.width, x1 + margin),
               min(im.height, y1 + margin))
        if box[2] <= box[0] or box[3] <= box[1]:
            continue
        os.makedirs(out, exist_ok=True)
        crop = im.crop(box)
        crop.info.clear()
        crop.save(os.path.join(out, item["id"] + ".png"), format="PNG", compress_level=6)
        item["crop"] = f"review/{item['id']}.png"
        item["crop_box"] = list(box)              # in pixels of the page: where "heads" lie in the crop
        n += 1
    for im in opened.values():
        im.close()
    return n


def review(job_dir):
    job = _load(os.path.join(job_dir, "job.json"))
    out = os.path.join(job_dir, "out")
    for name in sorted(os.listdir(out)):
        if name.endswith(".pdf"):
            normalize_pdf(os.path.join(out, name))
    bars = _load(os.path.join(out, "bars.json"))
    score = musicxml.read(os.path.join(out, "score.musicxml"))
    names = bars["parts"]
    readings = defaultdict(list)
    for n in score.notes:
        if not n.grace and not n.tie_stop:
            readings[(n.part, n.bar)].append(n)
    # a candidate model named by the job (the service's variant stage, variant_risk_model)
    model = risk_model.load(job.get("risk_model")) if job.get("risk_model") else risk_model.load()
    source = job.get("risk_source")
    # the pieces of the score (assemble's): each has a first bar that may be an upbeat
    starts = sorted({r["bar"] - r.get("piece_bar", r["bar"]) for r in bars["bars"]})
    piece_first, piece_last = risk_model.edges(score, starts)
    upbeat = risk_model.pickups(score, starts)  # {(part, bar)}: short by design, 0-based
    fill = risk_model.bar_fill(score, starts) if model else {}
    voted = support.load(out)                   # (part, bar) -> the word of every reader of the vote
    no_clef = support.starts(out)               # (part, bar) -> a line without a clef to trust
    # the shape signs (R6b; a model without weights for them scores as before)
    marks = risk_model.notations(os.path.join(out, "score.musicxml"))
    shape = risk_model.shape_signs(score, marks, starts) if model else {}
    sounding = defaultdict(list)                # every note that sounds in the bar, tied ones too
    for n in score.notes:
        if n.midi is not None and not n.grace:
            sounding[(n.part, n.bar)].append(n)
    # a reader job without the reading's onsets misjudged bars with a second voice entering
    # inside them; one that had them (support.onsets) is taken at its word
    for (part, bar), entries in ({} if support.onsets(out) else voted).items():
        voted[(part, bar)] = [support.correct(e, [(n.onset, n.midi, n.dur) for n in sounding[(part - 1, bar - 1)]
                                                  if n.staff == e["staff"]]) for e in entries]
    # an upbeat does not fill the metre and need not: the vote's veto for that is lifted
    for part, bar in sorted(upbeat):
        if (part + 1, bar + 1) in voted:
            voted[(part + 1, bar + 1)] = [support.upbeat(e) for e in voted[(part + 1, bar + 1)]]
    items = []
    for flag in job.get("problems", []) + bars["flags"]:
        kind = "bar" if "bar" in flag else "page" if "part" not in flag else "part"
        page = flag.get("page")
        if page is None and "bar" in flag:
            page = next((r["page"] for r in bars["bars"] if r["bar"] == flag["bar"]), None)
        risk = flag.get("risk")
        if risk is None and flag["code"] in PAGE_LOST:
            risk = STAFF_MISSING                 # R2: a page whose bars are not in the score
        # what is said of one bar of one part is shown with the bar's picture
        row = next((r for r in bars["bars"] if (r["part"], r["bar"]) == (flag.get("part"), flag.get("bar"))), None)
        items.append({"kind": kind, "page": page, "risk": risk,
                      **({"take": row["take"], "bbox": row["bbox"]} if row and row.get("bbox") else {}),
                      **({"bar": flag["bar"]} if "bar" in flag else {}),
                      **({"part": f"P{flag['part']}", "part_name": names[flag["part"] - 1]}
                         if "part" in flag and 0 < flag["part"] <= len(names) else
                         {"part": f"P{flag['part']}"} if "part" in flag else {}),
                      "reasons": [{k: v for k, v in flag.items() if k in ("code", "detail", "count")}]})
    # barlines other than plain ones. A repeat sign or a double barline the reader was sure
    # of is what such a page has and is not listed (until 25 Dec 2026 each was, as "unusual":
    # five of five on a songbook page, all of them printed there). Listed: a closing barline
    # inside a piece, and any the reader gave less than BARLINE_SURE.
    seen = {}
    for a in score.attrs:
        # every part carries the barline; the least sure reading of it counts
        if a.kind == "barline" and (a.left or a.bar not in piece_last):
            known = seen.setdefault((a.bar, a.value, a.left), [])
            if a.sure is not None:
                known.append(a.sure)
    for (bar, value, left), sure in sorted(seen.items()):
        row = next((r for r in bars["bars"] if r["bar"] == bar + 1), {})
        what = {"repeat-forward": "repeat sign (start)", "repeat-backward": "repeat sign (end)",
                "light-light": "double barline"}.get(value, f"{value} barline")
        where = "at the start of the bar" if left else "at the end of the bar"
        reasons = []
        if value in CLOSING and not left:
            reasons.append({"code": "attr.barline_unusual",
                            "detail": f"{value} barline before the end of the piece"})
        if sure and min(sure) < BARLINE_SURE:
            reasons.append({"code": "attr.barline_unsure",
                            "detail": f"{what} {where}: the reader gave it {min(sure):.2f} of 1; "
                                      "a plain barline is about as likely"})
        if reasons:
            items.append({"kind": "bar", "bar": bar + 1, "page": row.get("page"),
                          "risk": 0.3 if reasons[-1]["code"] == "attr.barline_unsure" else None,
                          "reasons": reasons})
    # a clef whose 8 below it was seen on some lines of the part only, or not quite
    doubted = {}
    for a in score.attrs:
        if a.kind != "clef" or not a.check or "seen" not in a.check:
            continue
        seen, of = (int(x) for x in a.check["seen"].split("/"))
        low, near = a.check.get("octave", "0") != "0", int(a.check.get("near", 0))
        if low and seen < of:
            why = (f"an 8 below the clef was seen on {seen} of the {of} lines of this part; it is "
                   "written an octave lower, check that")
        elif not low and (seen or near):
            why = (f"something like an 8 below the clef on {seen + near} of the {of} lines of this "
                   "part; it is written as it stands, and may sound an octave lower")
        else:
            continue
        doubted.setdefault(a.part, (a.bar, why))
    for part, (bar, why) in sorted(doubted.items()):
        row = next((r_ for r_ in bars["bars"] if (r_["part"], r_["bar"]) == (part + 1, bar + 1)), {})
        items.append({"kind": "part", "part": f"P{part + 1}", "part_name": names[part], "bar": bar + 1,
                      "page": row.get("page"), "risk": 0.3,
                      "reasons": [{"code": "attr.clef_uncertain", "detail": why}]})
    # the clef read against the one the work's manifest gives the part (job option
    # "part_clefs", written by `omrpipe work job`): a wrong clef moves every note of the
    # staff, and no other sign sees it
    told_clefs = job.get("part_clefs") or []
    clefs_read = defaultdict(list)              # part -> [(bar, clef)] in bar order
    for a in score.attrs:
        if a.kind == "clef" and a.staff == 1:
            clefs_read[a.part].append((a.bar, a.value))

    def clef_differs(part, bar):
        told = told_clefs[part] if part < len(told_clefs) else None
        read = None
        for at, value in clefs_read.get(part, []):
            if at > bar:
                break
            read = value
        if not told or not read:
            return None
        plain = (lambda c: re.sub(r"[+-]\d+$", "", c))
        if plain(read) == plain(told):        # the octave of a clef is attr.clef_uncertain's
            return None
        return read, told
    n_takes = sum(len(p.get("takes", [])) for p in job["pages"])
    apart = sum(1 for f in bars["flags"] if f["code"] == "vote.takes_disagree" and "bar" not in f)
    check = (_load(os.path.join(out, "check.json")) or {}).get("bars", {})
    by_bar = defaultdict(list)                  # (part, bar) -> the checker's word per staff
    for key, value in sorted(check.items()):
        m = re.fullmatch(r"P(\d+)/s\d+/b(\d+)", key)
        if m:
            by_bar[(int(m[1]), int(m[2]))].append(value)
    reader = risk_model.load_reader(out)        # (part, bar) -> the map reader's word
    for part, bar in sorted(upbeat):            # of an upbeat "does not fill the metre" says nothing
        if (part + 1, bar + 1) in reader:
            reader[(part + 1, bar + 1)] = risk_model.upbeat_word(reader[(part + 1, bar + 1)])
    variants = risk_model.load_variants(out)    # (part, bar) -> the variant stage's words
    for part, bar in sorted(upbeat):            # ... and neither does it in a variant's vote
        if (part + 1, bar + 1) in variants:
            variants[(part + 1, bar + 1)] = risk_model.upbeat_variants(variants[(part + 1, bar + 1)])
    ink = ledger_ink.load_ink(out)              # (part, bar) -> the pixel ledger's signs (E11d)
    # the staffs the map reader's finder saw on a page and homr did not read, and the
    # other way round (out/reader.json "pages"): a part of a page nobody looked at
    taken = {t["image"]: (p["page"], t["take"]) for p in job["pages"] for t in p.get("takes", [])}
    for pg in (_load(os.path.join(out, "reader.json")) or {}).get("pages", []):
        place = taken.get(os.path.normpath(os.path.join("out", pg["image"])).replace(os.sep, "/"))
        if place is None:
            continue
        for box in pg.get("missing", []):
            items.append({"kind": "page", "page": place[0], "take": place[1], "bbox": box,
                          "risk": STAFF_MISSING, "reasons": [{
                              "code": "layout.staff_missing",
                              "detail": "the map reader sees a staff here that the reading has "
                                        "nothing for: its bars are missing from the score"}]})
        for box in pg.get("extra", []):
            items.append({"kind": "page", "page": place[0], "take": place[1], "bbox": box,
                          "risk": STAFF_EXTRA, "reasons": [{
                              "code": "layout.staff_extra",
                              "detail": "the reading has a staff here that the map reader does "
                                        "not see: perhaps no staff, or one it could not find"}]})
    estimate = None
    if model and reader and not model["sources"].get(source):
        # no truth for this source: its base rate from where the map reader disagrees
        scored = []
        for row in bars["bars"]:
            key = (row["part"] - 1, row["bar"] - 1)
            mine = reader.get((row["part"], row["bar"]))
            if not row.get("shown", True) or row.get("fixed") or not sounding[key] or not mine:
                continue
            row = dict(row, reader=mine, variants=variants.get((row["part"], row["bar"])),
                       ink=ink.get((row["part"], row["bar"])))
            row["shape"] = shape.get(key)
            verdicts = by_bar.get((row["part"], row["bar"]), [])
            if risk_model.informed(sounding[key], verdicts, row):
                feats = risk_model.features(sounding[key], verdicts, fill.get(key, False), row)
                scored.append((risk_model.logit(feats, model), mine))
        estimate = risk_model.reader_base(scored)
    looked = flagged = confirmed = fixed = by_readers = 0
    layouts = {}                                # (page, take) -> the page's Layout, read when asked for
    layout_files = {(p["page"], t["take"]): t.get("layout") for p in job["pages"] for t in p.get("takes", [])}
    read_pages = {r["page"] for r in bars["bars"] if (r["part"], r["bar"]) in voted}   # pages the vote's readers read
    several = len({r.get("piece", 1) for r in bars["bars"]}) > 1
    for row in bars["bars"]:
        if not row.get("shown", True):
            continue                  # a part the page does not show: nothing to check
        if (row["part"], row["bar"]) in reader:
            row = dict(row, reader=reader[(row["part"], row["bar"])])
        if (row["part"] - 1, row["bar"] - 1) in shape:
            row = dict(row, shape=shape[(row["part"] - 1, row["bar"] - 1)])
        if (row["part"], row["bar"]) in variants:
            row = dict(row, variants=variants[(row["part"], row["bar"])])
        if (row["part"], row["bar"]) in ink:
            row = dict(row, ink=ink[(row["part"], row["bar"])])
        if row.get("fixed"):
            fixed += 1
            continue                  # written out by hand: nothing left to doubt
        notes = sorted(readings.get((row["part"] - 1, row["bar"] - 1), []),
                       key=lambda n: (n.onset, -(n.midi or 0)))
        reasons, risk = [], None
        verdicts = by_bar.get((row["part"], row["bar"]), [])
        found = False
        for v in verdicts:
            placed = {f["flag"] for f in v.get("flag_pos", [])}
            for f in v.get("flag_pos", []):
                reasons.append({"code": "e11." + f["flag"], "x": f["x"], "y": f["y"],
                                "detail": "the detector on the page image disagrees with the reading"})
            for flag in v.get("flags", []):
                if flag not in placed:
                    reasons.append({"code": "e11." + flag,
                                    "detail": "the detector on the page image disagrees with the reading"})
            found = found or bool(v.get("flags"))
        flagged += found
        for sig in row.get("signals", []):
            for code in sig["codes"]:
                reasons.append({"code": code, "note": sig["note"], "x": sig["x"], "y": sig["y"],
                                "detail": sig["detail"]})
            # an order, not a probability: more signs on one note come first
            risk = max(risk or 0, SIGN_RISK.get(len(sig["codes"]), SIGN_RISK[3]))
        takes = row.get("takes")
        if takes:
            found = True
            reasons.append({
                "code": "vote.takes_disagree",
                "detail": "the photos of this page were read differently here: "
                          + "; ".join(f"take {n}: {text or 'nothing'}"
                                      for n, text in sorted(takes["readings"].items()))
                          + f". Used: take {takes['used']}"
                          + ("" if takes["used"] == takes["carrier"] else
                             f" (the rest of the page is from take {takes['carrier']})")})
        if row.get("system_disputed"):
            # a reason, no risk: on the two bench pages with such systems the bars that
            # were read are wrong as often as elsewhere (4 of 40); the bars that were
            # not read are the wrong ones (layout.part_not_read)
            reasons.append({"code": "layout.system_disputed",
                            "detail": row["system_disputed"] + "; the bars of this system could "
                                      "not be laid side by side"})
        second = row.get("second") if row.get("second", {}).get("used") else None
        if second and not second["agrees"]:
            found = True
            reasons.append({"code": "vote.engines_disagree",
                            "detail": "the second reader has: " + (second["reading"] or "nothing")})
        votes = voted.get((row["part"], row["bar"]))
        # the pitches as the reading spells them in this bar: G sharp in A major, not A flat
        known = {n["midi"]: f"{n['step']}{'#' * n['alter']}{'b' * -n['alter']}{n['midi'] // 12 - 1}"
                 for n in marks.get((row["part"] - 1, row["bar"] - 1), []) if n["midi"] is not None}
        if votes:
            reasons += support.reasons(
                votes, [(n.onset, n.midi, n.dur) for n in sounding[(row["part"] - 1, row["bar"] - 1)]],
                known)
        elif row.get("reader") and not row["reader"]["agrees"]:
            reasons.append({"code": "reader.differs",
                            "detail": "the map reader has: " + row["reader"]["reading"]
                                      + ("" if row["reader"]["fill_ok"] else
                                         " (its own bar does not fill the metre)")})
        if found:
            risk = round(min(0.9, (risk or 0) + 0.3), 4)
        if model:
            # a probability instead of the count of signs: the model's, where the reader,
            # the checker, a second reader or a second take said anything about the bar
            key = (row["part"] - 1, row["bar"] - 1)
            if risk_model.informed(sounding[key], verdicts, row):
                feats = risk_model.features(sounding[key], verdicts, fill.get(key, False), row)
                risk = risk_model.risk(feats, model, source, estimate)
                if "bar.fill" in feats:
                    reasons.append({"code": "bar.length",
                                    "detail": "the notes and rests of a voice do not add up to the metre"})
                # a sign the model has no weight for yet (no source with a truth shows it)
                if any(k in feats and k not in model["weights"] for k in ("second.differs", "takes.differ")):
                    risk = max(risk, DISAGREE)
                if risk > VOTE_CAP and not found and votes and all(e.get("agrees") for e in votes) \
                        and support.counts(votes)["agree"] >= STRONG_VOTE \
                        and {n.staff for n in sounding[key]} <= {e["staff"] for e in votes} \
                        and all(k.startswith(OWN_DOUBT) for k in feats if k in model["weights"]):
                    reasons.append({"code": "vote.strong", "was": risk,
                                    "detail": f"{support.counts(votes)['agree']} of {len(support.READERS)} "
                                              "further readers have the same notes: the doubt of homr or "
                                              "of one reader alone does not mark the bar"})
                    risk = VOTE_CAP
            else:
                risk = None
        mine = row.get("reader")
        if mine and not mine["agrees"] and mine["fill_ok"] and mine["reading"] != "R" \
                and not sounding[(row["part"] - 1, row["bar"] - 1)]:
            # the reading has rests only, the map reader notes that fill the bar: a bar the
            # model was not fitted for (on 7 Ricordi movements 2 of 3 such bars were wrong)
            reasons.append({"code": "reader.notes_in_empty",
                            "detail": "the reading has only rests here, the map reader notes "
                                      "that fill the bar"})
            risk = max(risk or 0, DISAGREE)
        wrong_clef = clef_differs(row["part"] - 1, row["bar"] - 1) if notes else None
        if wrong_clef:
            reasons.append({"code": "attr.clef_differs",
                            "detail": f"the clef read here is {wrong_clef[0]}, the work's manifest "
                                      f"gives this part {wrong_clef[1]}: every note of the staff "
                                      "may be read on the wrong lines"})
            risk = max(risk or 0, CLEF_RISK)
        no_start = no_clef.get((row["part"], row["bar"])) if notes else None
        if no_start and not any(r["code"] in ("reader.no_clef", "reader.clef_doubt") for r in reasons):
            reasons.append(support.start_reason(no_start))       # also where no reader ran
        if any(r["code"] in ("reader.no_clef", "reader.clef_doubt") for r in reasons):
            # every reader stands on the same guessed or doubtful clef: what they agree on
            # confirms nothing, and every note of the line may be on the wrong lines
            risk = max(risk or 0, CLEF_RISK)
        if any(r["code"] == "reader.clef_inside" for r in reasons):
            risk = max(risk or 0, CLEF_INSIDE_RISK)
        if risk is not None and risk > VOTE_CAP:
            # a clef sign marks the bar after all: the vote's word is not the last one
            reasons = [r for r in reasons if r["code"] != "vote.strong"]
        if second and second["agrees"]:
            confirmed += 1
            if all(r["code"] == "vote.strong" for r in reasons):
                continue                      # two readers agree and nothing speaks against it
            reasons.append({"code": "vote.two_readers_agree",
                            "detail": "the second reader has the same notes"})
        else:
            checked = bool(verdicts) and all(v.get("checked") for v in verdicts)
            has_vote = bool(votes) or (row["page"] in read_pages and bool(row["notes"]))
            if checked:
                looked += 1
                left = sorted({x for v in verdicts for x in v.get("not_checked", [])})
                unsure = Counter(x["reason"] for v in verdicts for x in v.get("review", []))
                if not has_vote:              # beside the vote's readers it is not the one reading
                    reasons.append({"code": "vote.single_reading",
                                    "detail": "one reading; the detector compared its notes with the page"
                                              + ("; not checked: " + ", ".join(left) if left else "")})
                if unsure:
                    reasons.append({"code": "e11.unsure",
                                    "detail": "the detector itself was unsure: " + ", ".join(
                                        f"{k} x{n}" for k, n in sorted(unsure.items()))})
            if not votes and row["page"] in read_pages and row["notes"]:
                # the readers of the vote read this page and none of them has a bar here
                reasons.append({"code": "reader.no_bar",
                                "detail": "the further readers read fewer bars on this line of the page than "
                                          "the reading has, and none of their bars was laid on this one"})
                reasons.append({"code": "vote.readers_open",
                                "detail": f"0 of {len(support.READERS)} further readers have the same notes; "
                                          "that did not confirm the bar"})
            elif votes:
                # the readers of the vote had their word: say what it came to
                k = support.counts(votes)
                if all(e.get("agrees") for e in votes):
                    by_readers += 1
                    reasons.append({"code": "vote.readers_agree",
                                    "detail": f"{k['agree']} of {len(support.READERS)} further readers have "
                                              "the same notes"
                                              + (" (an upbeat: it need not fill the metre)"
                                                 if any(e.get("upbeat") for e in votes) else "")})
                else:
                    reasons.append({"code": "vote.readers_open",
                                    "detail": f"{k['agree']} of {len(support.READERS)} further readers have "
                                              "the same notes; that did not confirm the bar"})
            elif not checked:
                reasons.append({"code": "vote.unverified",
                                "detail": "one reading, no second reader"
                                          + ("" if check else " and no checker")
                                          + (", and the checker could not check this bar" if check else "")})
        if row["shared"]:
            reasons.append({"code": "asm.shared_notehead", "count": row["shared"],
                            "detail": "a note one voice had alone was given to both voices"})
        offer = None
        if votes:
            key = (row["part"] - 1, row["bar"] - 1)
            metre = risk_model._metre(risk_model._at(score.attrs, "time", *key))
            offer = support.suggestion(
                votes, [(n.onset, n.midi, n.dur) for n in sounding[key]],
                known, job.get("layout") == "choir", metre,
                {(n.onset, n.midi) for n in sounding[key] if n.tie_start})
            if offer and offer.get("kind") == "ddot":
                # the bar as read is short: 86 of 87 looked at had the second dot (31 Dec 2026)
                risk = max(risk or 0, DISAGREE)
            elif offer:
                # where its notes would stand on the page (the crop is cut wide enough for them)
                at = (row.get("page"), row.get("take"))
                if at not in layouts:
                    path = os.path.join(job_dir, layout_files.get(at) or "")
                    layouts[at] = Layout(path) if os.path.isfile(path) else None
                lay = layouts[at]
                there = _offer_heads(
                    offer["fix"], [n for n in sounding[(row["part"] - 1, row["bar"] - 1)] if n.staff == 1],
                    risk_model._at(score.attrs, "clef", row["part"] - 1, row["bar"] - 1),
                    lambda x: _staff_at(lay, row.get("system"), row.get("staff"), x))
                if there:
                    offer["heads"] = there
        items.append({"kind": "bar", "part": f"P{row['part']}",
                      "part_name": names[row["part"] - 1], "bar": row["bar"],
                      "page": row["page"], "take": row["take"], "bbox": row["bbox"],
                      **({"piece": row["piece"], "piece_bar": row["piece_bar"]} if several else {}),
                      "risk": risk, "reasons": reasons,
                      **({"readers": support.counts(votes)} if votes else {}),
                      **({"suggestion": offer} if offer else {}),
                      **_heads(sounding[(row["part"] - 1, row["bar"] - 1)], known, row),
                      "winner": " ".join(musicxml.fmt(n.onset, n.midi, n.dur, known.get(n.midi))
                                         for n in notes)})
    lyric_lines = bars.get("lyrics", [])
    for line in lyric_lines:
        reasons = []
        fit = [p for p in line["problems"] if "syllable" in p or "notes" in p]
        strange = [p for p in line["problems"] if p not in fit]
        if fit:
            reasons.append({"code": "lyrics.syllable_count", "detail": "; ".join(fit)})
        if strange:
            reasons.append({"code": "lyrics.unknown_word", "detail": "; ".join(strange)})
        if line["conf"] < 75:
            reasons.append({"code": "lyrics.low_ocr_confidence",
                            "detail": f"the text reader gave this line {line['conf']} of 100"})
        if not reasons:
            continue
        items.append({"kind": "lyric_line", "part": f"P{line['part']}",
                      "part_name": names[line["part"] - 1], "verse": line["verse"],
                      "bar": line["first_bar"], "last_bar": line["last_bar"], "page": line["page"],
                      "take": next((r_["take"] for r_ in bars["bars"] if r_["page"] == line["page"]), 1),
                      "bbox": line["bbox"], "risk": 0.3 if fit else 0.1 if line["conf"] < 75 else None,
                      "reasons": reasons, "winner": line["text"],
                      "read": line.get("read", line["text"])})
    # a page where the reader doubts much of what it read: another photo may read better
    for page in sorted({r_["page"] for r_ in bars["bars"]}):
        on_page = [i for i in items if i["kind"] == "bar" and i.get("page") == page and "bbox" in i]
        doubted = sum(1 for i in on_page if (i["risk"] or 0) >= MARK_RISK)
        shown = sum(1 for r_ in bars["bars"] if r_["page"] == page and r_.get("shown", True))
        if shown >= RETAKE_BARS and doubted >= RETAKE_SHARE * shown:
            items.append({"kind": "page", "page": page, "risk": None, "reasons": [{
                "code": "image.retake_suggested",
                "detail": f"{doubted} of the {shown} part-bars on this page carry a sign of doubt; "
                          "another photo of the page (flat, sharp, evenly lit) can be added as a "
                          "further take and the job run again"}]})
    # key: what the item is about, the same after another run (the id is a place in
    # this list); verdicts are stored under it
    keys = Counter()
    for i, item in enumerate(items):
        item["id"] = f"r{i + 1:04d}"
        if item["kind"] == "bar" and "part" in item:
            key = f"bar:{item['part']}:{item['bar']}"
        elif item["kind"] == "lyric_line":
            key = f"lyric:{item['part']}:{item['verse']}:{item['bar']}"
        else:
            key = ":".join(str(x) for x in (item["kind"], item.get("part") or item.get("page") or "",
                                            item.get("bar") or "", item["reasons"][0]["code"]))
        keys[key] += 1
        item["key"] = key if keys[key] == 1 else f"{key}:{keys[key]}"
    # what needs a look first comes first; the ids keep the order of the score
    items.sort(key=lambda i: (-(i["risk"] or 0), i["id"]))
    crops = _crops(job_dir, job, items)
    nbars = max((r["bar"] for r in bars["bars"]), default=0)
    unverified = sum(1 for i in items if any(r["code"] in ("vote.unverified", "vote.readers_open")
                                             for r in i["reasons"]))
    # hard print: the share of the bars with notes that are marked (omrpipe/adapt.py
    # HARD_PRINT, 0.30: Ricordi's engraved vocal score 11-12 %, Taize phone photos 24 %, the
    # Requiem's 1-bit scan 68 %): above it the review says so, with a 95 % interval
    with_notes = {(r_["part"], r_["bar"]) for r_ in bars["bars"] if r_.get("shown", True) and r_.get("notes")}
    marked_notes = {(int(i["part"][1:]), i["bar"]) for i in items if i["kind"] == "bar" and i.get("part")
                    and i.get("bar") and (i["risk"] or 0) >= MARK_RISK} & with_notes
    hard = hard_print(len(marked_notes), len(with_notes))
    summary = {
        "bars": nbars, "parts": names, "staff_bars": len(bars["bars"]),
        "to_check": len(items), "unverified": unverified,
        "pages_read": len(bars["pages"]), "pages": len(job["pages"]),
        "takes": n_takes, "takes_not_compared": apart,
        **({"calibration": "pooled",
            "risk_meaning": "the probability that the bar is wrong: the weights of the signs are "
                            f"fitted over {len(model['sources'])} sources that have a truth, the "
                            "base rate of this source is " + risk_model.base(model, source, estimate)[1]
                            + f"; bars from {MARK_RISK} on are marked; null = nothing to judge by",
            "risk_base": round(1 / (1 + math.exp(-risk_model.base(model, source, estimate)[0])), 4),
            "marked": sum(1 for i in items if i["kind"] == "bar" and (i["risk"] or 0) >= MARK_RISK)}
           if model else
           {"calibration": "none",
            "risk_meaning": "an order only: 0.1, 0.3 and 0.6 stand for one, two and three signs of "
                            "doubt of the reader on one note, 0.3 more for a finding of the detector; "
                            "not probabilities"}),
        "checked_by_detector": looked, "flagged_by_detector": flagged,
        "confirmed_by_second_reader": confirmed, "fixed_by_hand": fixed,
        **({"confirmed_by_readers": by_readers, "readers_agree": support.tally(voted),
            "suggestions": sum(1 for i in items if "suggestion" in i)} if voted else {}),
        "crops": crops,
        "passed_through_unchecked": bars["passed_through"],
        "not_read": [x for x in NOT_READ if x != "lyrics" or not lyric_lines],
        "lyrics": {"lines": len(lyric_lines), "verses": len({l["verse"] for l in lyric_lines}),
                   "lines_listed": sum(1 for i in items if i["kind"] == "lyric_line"),
                   "checked": "read once by one text reader, not cross-checked"},
        "marked_share": hard,
        "sentence": ((hard["sentence"] + f" (95 % interval {100 * hard['ci95'][0]:.0f}-"
                      f"{100 * hard['ci95'][1]:.0f} %); " if hard["hard_print"] else "")
                     + (hard["reenter"]["advice"] + "; " if hard.get("reenter") else "")
                     + f"{nbars} bars in {len(names)} part(s); "
                     + (f"the detector compared {looked} part-bars with the page and disagrees in "
                        f"{flagged}; " if check else "")
                     + (f"a second reader has the same notes in {confirmed} part-bars; " if confirmed
                        else "")
                     + (f"the further readers confirm {by_readers} part-bars; " if voted else "")
                     + (f"{fixed} part-bar(s) were written out by hand; " if fixed else "")
                     + f"{unverified} part-bars are unverified; "
                     f"{sum(1 for i in items if (i['risk'] or 0) >= MARK_RISK and i['kind'] == 'bar')} "
                     "bars are marked for review; "
                     + (f"lyrics: {len(lyric_lines)} lines in "
                        f"{len({l['verse'] for l in lyric_lines})} verse(s), read once and not "
                        "cross-checked." if lyric_lines else "no lyrics were read.")),
    }
    if job.get("variant_stage"):                 # the variant stage: ran, or why not
        summary["variant_stage"] = job["variant_stage"]
    _dump({"summary": summary, "items": items}, os.path.join(out, "review.json"))
    inputs = []
    for page in job["pages"]:
        for take in page.get("takes", []):
            digest = take.get("sha256")
            src = os.path.join(job_dir, take.get("upload") or take["image"])
            if not digest and os.path.exists(src):
                digest = _sha256(src)
            inputs.append({"page": page["page"], "take": take["take"], "sha256": digest})
    _dump({"pipeline": f"omrpipe {VERSION}",
           "engines": _load(os.path.join(job_dir, "engines.json"), {}),
           "options": {k: job.get(k) for k in ("title", "layout", "part_names", "joins", "fixes",
                                                "language", "split_pieces")}
           | ({"risk_source": source} if source else {})
           | ({"risk_model": job["risk_model"]} if job.get("risk_model") else {}),
           **({"reader": {k: v for k, v in (_load(os.path.join(out, "reader.json")) or {}).items()
                          if k in ("model", "model_sha256")}} if reader else {}),
           "inputs": inputs}, os.path.join(out, "provenance.json"))
    return 0


def pack(job_dir):
    """A zip whose bytes depend only on the files in it: fixed order, times and modes."""
    out = os.path.join(job_dir, "out")
    epoch = int(os.environ.get("SOURCE_DATE_EPOCH", "0"))
    stamp = time.gmtime(max(epoch, 315532800))[:6]          # zip cannot go before 1980
    tmp = os.path.join(out, "result.zip.tmp")
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        crops = sorted("review/" + f for f in os.listdir(os.path.join(out, "review"))) \
            if os.path.isdir(os.path.join(out, "review")) else []
        pieces = sorted(f for f in os.listdir(out) if PIECE.fullmatch(f))
        for name in RESULT_FILES + pieces + crops:
            path = os.path.join(out, name)
            if not os.path.exists(path):
                continue
            info = zipfile.ZipInfo(name, date_time=stamp)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            with open(path, "rb") as f:
                z.writestr(info, f.read(), compresslevel=9)
    os.replace(tmp, os.path.join(out, "result.zip"))
    return 0
