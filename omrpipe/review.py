"""review: the double-check list, the provenance record and the result archive.

usage: omrpipe review --job DIR      writes DIR/out/review.json and provenance.json
       omrpipe pack --job DIR        writes DIR/out/result.zip

As long as a bar has one reading and no check, it is listed as unverified: the list
says what is not known, it does not hide it. Risks are null until a checker or a
second reading gives a number.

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

from . import VERSION, musicxml
from . import risk as risk_model
from . import ledger_ink, support
from .adapt import hard_print

PIECE = re.compile(r"piece-\d+\.(musicxml|ly|pdf)")
QUIET = ("vote.unverified", "vote.single_reading", "e11.unsure", "vote.two_readers_agree")     # no crop for these alone
SIGN_RISK = {1: 0.1, 2: 0.3, 3: 0.6}    # without a risk model: an order by the number of signs
STAFF_MISSING = 0.9                    # a staff only the map reader's finder sees
# pages whose bars are not in the score at all (R2): no reading (homr crashed), or not used
# and without a bar count, so not even placeholders; listed with the staff_missing risk (a
# page item: the bar counts and the marked share do not change)
PAGE_LOST = {"engine.failed", "layout.bars_unknown"}
STAFF_EXTRA = 0.05                     # a staff of the reading the finder does not see: listed,
                                       # not marked (the finder misses staffs of rests only)
DISAGREE = 0.5                         # two readers or takes differ and the model has no weight for it
CLEF_RISK = 0.5                        # the clef read is not the clef the manifest gives the part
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
    fill = risk_model.bar_fill(score) if model else {}
    voted = support.load(out)                   # (part, bar) -> the word of every reader of the vote
    # the shape signs (R6b; a model without weights for them scores as before)
    marks = risk_model.notations(os.path.join(out, "score.musicxml")) if model or voted else {}
    shape = risk_model.shape_signs(score, marks) if model else {}
    sounding = defaultdict(list)                # every note that sounds in the bar, tied ones too
    for n in score.notes:
        if n.midi is not None and not n.grace:
            sounding[(n.part, n.bar)].append(n)
    # a reader job without the reading's onsets misjudged bars with a second voice entering
    # inside them; one that had them (support.onsets) is taken at its word
    for (part, bar), entries in ({} if support.onsets(out) else voted).items():
        voted[(part, bar)] = [support.correct(e, [(n.onset, n.midi, n.dur) for n in sounding[(part - 1, bar - 1)]
                                                  if n.staff == e["staff"]]) for e in entries]
    items = []
    for flag in job.get("problems", []) + bars["flags"]:
        kind = "bar" if "bar" in flag else "page" if "part" not in flag else "part"
        page = flag.get("page")
        if page is None and "bar" in flag:
            page = next((r["page"] for r in bars["bars"] if r["bar"] == flag["bar"]), None)
        risk = flag.get("risk")
        if risk is None and flag["code"] in PAGE_LOST:
            risk = STAFF_MISSING                 # R2: a page whose bars are not in the score
        items.append({"kind": kind, "page": page, "risk": risk,
                      **({"bar": flag["bar"]} if "bar" in flag else {}),
                      **({"part": f"P{flag['part']}", "part_name": names[flag["part"] - 1]}
                         if "part" in flag and 0 < flag["part"] <= len(names) else
                         {"part": f"P{flag['part']}"} if "part" in flag else {}),
                      "reasons": [{k: v for k, v in flag.items() if k in ("code", "detail", "count")}]})
    last = max(score.bars, default=0)
    seen = {}
    for a in score.attrs:
        # every part carries the barline; the least sure reading of it counts
        if a.kind == "barline" and a.bar + 1 < last:
            known = seen.setdefault((a.bar, a.value), [])
            if a.sure is not None:
                known.append(a.sure)
    for (bar, value), sure in sorted(seen.items()):
        row = next((r for r in bars["bars"] if r["bar"] == bar + 1), {})
        reasons = [{"code": "attr.barline_unusual",
                    "detail": f"{value} barline before the end of the piece"}]
        if sure and min(sure) < BARLINE_SURE:
            reasons.append({"code": "attr.barline_unsure",
                            "detail": f"the reader gave this barline {min(sure):.2f} of 1; "
                                      "a plain barline is about as likely"})
        items.append({"kind": "bar", "bar": bar + 1, "page": row.get("page"),
                      "risk": 0.3 if len(reasons) > 1 else None, "reasons": reasons})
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
    variants = risk_model.load_variants(out)    # (part, bar) -> the variant stage's words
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
    looked = flagged = confirmed = fixed = 0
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
        if votes:
            reasons += support.reasons(
                votes, [(n.onset, n.midi, n.dur) for n in sounding[(row["part"] - 1, row["bar"] - 1)]])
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
        if second and second["agrees"]:
            confirmed += 1
            if not reasons:
                continue                      # two readers agree and nothing speaks against it
            reasons.append({"code": "vote.two_readers_agree",
                            "detail": "the second reader has the same notes"})
        elif verdicts and all(v.get("checked") for v in verdicts):
            looked += 1
            left = sorted({x for v in verdicts for x in v.get("not_checked", [])})
            unsure = Counter(x["reason"] for v in verdicts for x in v.get("review", []))
            reasons.append({"code": "vote.single_reading",
                            "detail": "one reading; the detector compared its notes with the page"
                                      + ("; not checked: " + ", ".join(left) if left else "")})
            if unsure:
                reasons.append({"code": "e11.unsure",
                                "detail": "the detector itself was unsure: " + ", ".join(
                                    f"{k} x{n}" for k, n in sorted(unsure.items()))})
        else:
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
                {n["midi"]: f"{n['step']}{'#' * n['alter']}{'b' * -n['alter']}{n['midi'] // 12 - 1}"
                 for n in marks.get(key, []) if n["midi"] is not None},
                job.get("layout") == "choir", metre)
        items.append({"kind": "bar", "part": f"P{row['part']}",
                      "part_name": names[row["part"] - 1], "bar": row["bar"],
                      "page": row["page"], "take": row["take"], "bbox": row["bbox"],
                      **({"piece": row["piece"], "piece_bar": row["piece_bar"]} if several else {}),
                      "risk": risk, "reasons": reasons,
                      **({"readers": support.counts(votes)} if votes else {}),
                      **({"suggestion": offer} if offer else {}),
                      "winner": " ".join(musicxml.fmt(n.onset, n.midi, n.dur) for n in notes)})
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
    unverified = sum(1 for i in items if any(r["code"] == "vote.unverified" for r in i["reasons"]))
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
        **({"readers_agree": support.tally(voted),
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
