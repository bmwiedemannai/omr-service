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
import os
import re
import time
import zipfile
from collections import defaultdict

from . import VERSION, musicxml

NOT_READ = ["lyrics", "chord symbols", "tablature", "percussion notation", "handwriting"]
RESULT_FILES = ["score.musicxml", "score.ly", "score.pdf", "review.json", "provenance.json"]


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


def review(job_dir):
    job = _load(os.path.join(job_dir, "job.json"))
    out = os.path.join(job_dir, "out")
    if os.path.exists(os.path.join(out, "score.pdf")):
        normalize_pdf(os.path.join(out, "score.pdf"))
    bars = _load(os.path.join(out, "bars.json"))
    score = musicxml.read(os.path.join(out, "score.musicxml"))
    names = bars["parts"]
    readings = defaultdict(list)
    for n in score.notes:
        if not n.grace and not n.tie_stop:
            readings[(n.part, n.bar)].append(n)
    items = []
    for flag in job.get("problems", []) + bars["flags"]:
        kind = "page" if "part" not in flag else "part"
        items.append({"kind": kind, "page": flag.get("page"), "risk": None,
                      **({"part": f"P{flag['part']}"} if "part" in flag else {}),
                      "reasons": [{k: v for k, v in flag.items() if k in ("code", "detail", "count")}]})
    last = max(score.bars, default=0)
    seen = set()
    for a in score.attrs:
        if a.kind == "barline" and a.bar + 1 < last and (a.bar, a.value) not in seen:
            seen.add((a.bar, a.value))
            row = next((r for r in bars["bars"] if r["bar"] == a.bar + 1), {})
            items.append({"kind": "bar", "bar": a.bar + 1, "page": row.get("page"), "risk": None,
                          "reasons": [{"code": "attr.barline_unusual",
                                       "detail": f"{a.value} barline before the end of the piece"}]})
    takes_unused = sum(max(0, len(p.get("takes", [])) - 1) for p in job["pages"])
    for row in bars["bars"]:
        notes = sorted(readings.get((row["part"] - 1, row["bar"] - 1), []),
                       key=lambda n: (n.onset, -(n.midi or 0)))
        reasons = [{"code": "vote.unverified",
                    "detail": "one reading, no second reader and no checker yet"}]
        if row["shared"]:
            reasons.append({"code": "asm.shared_notehead", "count": row["shared"],
                            "detail": "a note one voice had alone was given to both voices"})
        items.append({"kind": "bar", "part": f"P{row['part']}",
                      "part_name": names[row["part"] - 1], "bar": row["bar"],
                      "page": row["page"], "take": row["take"], "bbox": row["bbox"],
                      "risk": None, "reasons": reasons,
                      "winner": " ".join(musicxml.fmt(n.onset, n.midi, n.dur) for n in notes)})
    for i, item in enumerate(items):
        item["id"] = f"r{i + 1:04d}"
    nbars = max((r["bar"] for r in bars["bars"]), default=0)
    unverified = sum(1 for i in items if any(r["code"] == "vote.unverified" for r in i["reasons"]))
    summary = {
        "bars": nbars, "parts": names, "staff_bars": len(bars["bars"]),
        "to_check": len(items), "unverified": unverified,
        "pages_read": len(bars["pages"]), "pages": len(job["pages"]),
        "takes_not_used": takes_unused,
        "calibration": "none",
        "passed_through_unchecked": bars["passed_through"],
        "not_read": NOT_READ,
        "sentence": (f"{nbars} bars in {len(names)} part(s); all {unverified} part-bars are "
                     "unverified (one reader, no checker yet); "
                     f"{len(items) - unverified} other item(s) to look at; "
                     + ("lyrics are not read." if not bars["passed_through"].get("lyric")
                        else "lyrics are passed through unchecked.")),
    }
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
           "options": {k: job.get(k) for k in ("title", "layout", "part_names")},
           "inputs": inputs}, os.path.join(out, "provenance.json"))
    return 0


def pack(job_dir):
    """A zip whose bytes depend only on the files in it: fixed order, times and modes."""
    out = os.path.join(job_dir, "out")
    epoch = int(os.environ.get("SOURCE_DATE_EPOCH", "0"))
    stamp = time.gmtime(max(epoch, 315532800))[:6]          # zip cannot go before 1980
    tmp = os.path.join(out, "result.zip.tmp")
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for name in RESULT_FILES:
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
