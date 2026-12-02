"""ledger: every page of a source accounted for (R2, completeness).

usage: omrpipe work ledger WORK.json SOURCE [--survey SURVEY.json ...] [--out FILE]

Nothing may disappear silently: every page of the source (every page of its PDF, every
photo of its "files") gets one status, and every movement a bar count that says what
is missing:

- "read": the page was read as the manifest says, every staff the finder sees has a
  reading, no bar on it carries a review mark;
- "marked": read, but something on it is marked for review: bars at or above the
  review threshold, a staff the finder sees and the reading has nothing for
  (layout.staff_missing), a staff with another number of bars than its system
  (layout.bar_misplaced: which bar is which is not known);
- "not read", with the reason: homr gave no reading (engine.failed: a crash), the
  systems found are not the ones the manifest names (layout.staves_not_as_told: a
  system cut in pieces, a staff lost), the movement has no job (no staff map in the
  manifest, or the job was not run), the page lies outside every movement of the
  manifest (title, preface, a movement the manifest does not take), or a reason the
  manifest gives (source "page_notes": {page: reason}).

Per movement: the bars of the score, the part-bars read, the placeholders (bars of a
page that was not used), the marked part-bars, and the bars missing from the score
with how that number is known:
- "told": the manifest gives the movement's bars ("bars") or the page's ("page_bars");
- "finder": a page homr did not read at all is counted by the map reader's survey
  (e11c_survey.py: bars per system as the reader reads them, the spread over the
  staffs of the system as the range);
- "none": nothing is missing as far as the reading and the manifest go.
A movement the work names but the source has no pages for, or a song that could not be
placed (work "movements": {"not_read": reason}), is listed with its bars ("bars") as
missing.

The survey also gives an independent bar count of every surveyed page: where it
differs from the reading's by more than its spread, the movement says so
("bars_finder" against "bars_score"). This is a cross-check, not a correction.

Output: WORK_DIR/work/SOURCE/ledger.json (or --out) and a summary on stdout.
Deterministic: no clock, sorted keys.
"""
import glob
import json
import os
import re
import subprocess
from collections import Counter, defaultdict

from .risk import MARK_RISK

STATUS_ORDER = {"read": 0, "marked": 1, "not read": 2}


def _load(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _dump(obj, path):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, indent=1, sort_keys=True, ensure_ascii=False)
        f.write("\n")


def pdf_pages(path):
    """Number of pages of a PDF (pdfinfo), None if it cannot be told."""
    try:
        out = subprocess.run(["pdfinfo", path], capture_output=True, text=True, check=True).stdout
    except (OSError, subprocess.CalledProcessError):
        return None
    m = re.search(r"^Pages:\s+(\d+)", out, re.M)
    return int(m[1]) if m else None


def load_surveys(paths):
    """{key: survey page}: keyed by the image's real path and by its path within its
    job (mNN/page/pNNN-t1.png), so a survey made on a copy of the job tree still matches;
    a page outside every job, rendered as pdf-NNN.png, also as "pdf:NNN"."""
    pages = {}
    for path in paths or []:
        data = _load(path) or {}
        for pg in data.get("pages", []):
            img = pg["image"]
            pages[os.path.realpath(img)] = pg
            parts = os.path.normpath(img).split(os.sep)
            if len(parts) >= 3:
                pages["/".join(parts[-3:])] = pg
            m = re.fullmatch(r"pdf-?0*(\d+)\.png", os.path.basename(img))
            if m:                            # a page outside the jobs, rendered as pdf-NNN.png
                pages[f"pdf:{int(m[1])}"] = pg
    return pages


def survey_of(surveys, image, pdf=None):
    """The survey of a job's page image, else of the PDF page rendered on its own."""
    if not surveys:
        return None
    hit = surveys.get(os.path.realpath(image)) if image else None
    if hit is None and image:
        parts = os.path.normpath(image).split(os.sep)
        hit = surveys.get("/".join(parts[-3:]))
    if hit is None and pdf is not None:
        hit = surveys.get(f"pdf:{pdf}")
    return hit


def survey_bars(sv, systems=None):
    """(bars, lo, hi) of a surveyed page: the systems' bar counts by the reader, all
    systems or those with the given indexes; None without a count."""
    if not sv:
        return None
    idx = range(len(sv.get("system_bars", []))) if systems is None else systems
    n = lo = hi = 0
    for i in idx:
        if i >= len(sv["system_bars"]) or sv["system_bars"][i] is None:
            return None
        n += sv["system_bars"][i]
        spread = sv["system_bars_spread"][i] or [sv["system_bars"][i]] * 2
        lo += spread[0]
        hi += spread[1]
    return n, lo, hi


def told_partition(sv, nsys):
    """The surveyed staffs of a page cut into the number of systems the manifest gives,
    at the nsys - 1 widest gaps, and per piece the most frequent bar count of its staffs
    with notes: a survey with system_bars like survey_bars() reads. The finder's own
    grouping splits systems no line joins (a 1-bit full score), and every piece would
    count the system's bars again; the manifest knows how many systems a page has."""
    from collections import Counter as _C
    st = sv.get("staves") or []
    if not st or not nsys or nsys > len(st):
        return None
    gaps = sorted(range(1, len(st)), key=lambda i: (-(st[i]["y"] - st[i - 1]["y"]), i))[:nsys - 1]
    cuts = [0] + sorted(gaps) + [len(st)]
    bars, spread = [], []
    for a, b in zip(cuts, cuts[1:]):
        counts = [x["bars"] for x in st[a:b] if x.get("bars") and x.get("notes")] or \
                 [x["bars"] for x in st[a:b] if x.get("bars")]
        bars.append(_C(counts).most_common(1)[0][0] if counts else None)
        spread.append([min(counts), max(counts)] if counts else None)
    return {"system_bars": bars, "system_bars_spread": spread}


def _told_systems(spec):
    """Indexes of the systems of a page that belong to the movement (not "skip")."""
    if not isinstance(spec, list):
        return None
    return [i for i, s in enumerate(spec) if s != "skip"]


def movement_ledger(work, source, mvt, surveys):
    """The pages of one movement's job: [(pdf page, entry)], and the movement's counts."""
    from . import work as W
    m = W._mvt(work, source, mvt)
    first, last = m["pages"]
    job = W.job_dir(work, source, mvt)
    entries = {}
    counts = {"movement": int(mvt), "pages": [first, last]}
    has_map = bool(m.get("staves") or m.get("page_staves"))
    bars_json = _load(os.path.join(job, "out", "bars.json"))
    work_bars = _load(os.path.join(job, "out", "work-bars.json"))
    if not has_map or bars_json is None or work_bars is None:
        reason = ("no job: the manifest has no staff map for this movement (which staff is "
                  "which part); its pages were not read" if not has_map else
                  "no job: the movement's job was not run (no out/bars.json or work-bars.json)")
        if m.get("note"):
            reason += f" ({m['note']})"
        est = 0
        known = True
        for pdf in range(first, last + 1):
            image = os.path.join(job, "page", f"p{pdf - first + 1:03d}-t1.png")
            sv = survey_of(surveys, image, pdf)
            sb = survey_bars(sv)
            entries[pdf] = {"status": "not read", "reason": reason,
                            **({"bars_finder": list(sb)} if sb else {})}
            if sb:
                est += sb[0]
            else:
                known = False
        told = m.get("bars") or next((x.get("bars") for x in work.get("movements", [])
                                      if x["nr"] == int(mvt)), None)
        counts.update({"job": False, "reason": reason, "bars_score": 0, "part_bars": 0,
                       "part_bars_read": 0, "placeholders": 0, "marked": 0})
        if told:
            counts.update({"bars_missing": told, "missing_from": "told"})
        elif known:
            counts.update({"bars_missing": est, "missing_from": "finder"})
        else:
            counts.update({"bars_missing": None, "missing_from": "unknown"})
        return entries, counts
    job_spec = _load(os.path.join(job, "job.json")) or {}
    staves_told, bars_told = W._page_spec(work, source, mvt)
    flags = bars_json.get("flags", [])
    by_page = defaultdict(list)
    for f in flags:
        if "page" in f:
            by_page[f["page"]].append(f)
    rows_by_page = defaultdict(list)
    for r in bars_json.get("bars", []):
        rows_by_page[r["page"]].append(r)
    ids = [p["id"] for p in work["parts"]]
    risk = {}
    for pi, part in enumerate(ids):
        for b in work_bars.get(part, []):
            risk[(pi + 1, b["bar"])] = b
    review = _load(os.path.join(job, "out", "review.json")) or {}
    missing_staffs = Counter()
    for item in review.get("items", []):
        if item.get("kind") == "page" and any(r["code"] == "layout.staff_missing"
                                              for r in item.get("reasons", [])):
            missing_staffs[item["page"]] += 1
    reader = _load(os.path.join(job, "out", "reader.json")) or {}
    found = {}
    for pg in reader.get("pages", []):
        name = os.path.basename(pg["image"])
        if re.fullmatch(r"p\d{3}-t1\.png", name):
            found[int(name[1:4])] = pg
    job_pages = [p["page"] for p in job_spec.get("pages", [])] or list(range(1, last - first + 2))
    nbars = max((r["bar"] for r in bars_json.get("bars", [])), default=0)
    totals = Counter()
    missing = []                     # (page, (n, lo, hi) or None) of pages with no bars in the score
    finder_total = [0, 0, 0]
    finder_pages = 0
    for page in job_pages:
        pdf = first + page - 1
        image = os.path.join(job, "page", f"p{page:03d}-t1.png")
        sv = survey_of(surveys, image, pdf)
        spec = staves_told.get(str(page))
        mine = _told_systems(spec)
        if spec is not None and not mine:
            entries[pdf] = {"status": "skip", "reason": "systems of another movement only"}
            continue
        codes = Counter(f["code"] for f in by_page.get(page, []))
        rows = rows_by_page.get(page, [])
        shown = [r for r in rows if r.get("shown", True)]
        bars_here = sorted({r["bar"] for r in rows})
        sb = survey_bars(told_partition(sv, len(spec)) if sv and isinstance(spec, list) else sv,
                         mine if isinstance(spec, list) else None)
        e = {"bars": [bars_here[0], bars_here[-1]] if bars_here else None,
             "staffs_told": sum(len(s) for s in spec if s != "skip") if spec else None,
             "staffs_found": found.get(page, {}).get("staves_found"),
             "staffs_layout": found.get(page, {}).get("staves_layout")}
        if sb:
            e["bars_finder"] = list(sb)
            if bars_here:
                finder_total = [a + b for a, b in zip(finder_total, sb)]
                finder_pages += 1
        if codes["engine.failed"]:
            told_n = bars_told.get(str(page))
            told_n = sum(told_n) if isinstance(told_n, list) else None
            e.update({"status": "not read", "reason": "homr gave no reading of this page "
                      "(engine.failed: it crashed); its bars are not in the score"})
            if told_n:
                missing.append((page, (told_n, told_n, told_n), "told"))
            else:
                missing.append((page, sb, "finder" if sb else "unknown"))
            totals["pages_not_read"] += 1
        elif codes["layout.staves_not_as_told"]:
            detail = next(f["detail"] for f in by_page[page] if f["code"] == "layout.staves_not_as_told")
            placeholders = sum(1 for r in shown)
            e.update({"status": "not read", "reason": "layout.staves_not_as_told: " + detail,
                      "placeholders": placeholders, "placeholder_bars": len(bars_here)})
            if codes["layout.bars_unknown"]:
                e["reason"] += "; the job does not say how many bars it has (page_bars)"
            if not bars_here:                # not even placeholders: its bars are not in the score
                told_n = bars_told.get(str(page))
                told_n = sum(told_n) if isinstance(told_n, list) else None
                if told_n:
                    missing.append((page, (told_n, told_n, told_n), "told"))
                else:
                    missing.append((page, sb, "finder" if sb else "unknown"))
            totals["pages_not_read"] += 1
        else:
            marked = [r for r in shown if (risk.get((r["part"], r["bar"])) or {}).get("risk", 0) >= MARK_RISK]
            misplaced = codes["layout.bar_misplaced"]
            reasons = []
            if missing_staffs[page]:
                reasons.append(f"{missing_staffs[page]} staff(s) the finder sees have no reading "
                               "(layout.staff_missing)")
            if misplaced:
                reasons.append(f"{codes['layout.barcount_mismatch']} staff(s) with another number "
                               f"of bars than their system ({misplaced} bars, layout.bar_misplaced)")
            if marked:
                reasons.append(f"{len(marked)} of {len(shown)} part-bars marked")
            e.update({"status": "marked" if reasons else "read",
                      **({"reason": "; ".join(reasons)} if reasons else {}),
                      "part_bars": len(shown), "marked": len(marked)})
            totals["pages_marked" if reasons else "pages_read"] += 1
        entries[pdf] = e
    part_bars = read = placeholders = marked = 0
    for (pi, bar), b in risk.items():
        if not b.get("shown", True):
            continue
        part_bars += 1
        if {"layout.page_not_read", "layout.bar_misplaced"} & set(b.get("marks", [])):
            placeholders += "layout.page_not_read" in b["marks"]
        if "layout.page_not_read" not in b.get("marks", []):
            read += 1
        marked += b.get("risk", 0) >= MARK_RISK
    counts.update({"job": True, "bars_score": nbars, "part_bars": part_bars,
                   "part_bars_read": read, "placeholders": placeholders, "marked": marked,
                   **{k: totals[k] for k in ("pages_read", "pages_marked", "pages_not_read")}})
    told = m.get("bars") or next((x.get("bars") for x in work.get("movements", [])
                                  if x["nr"] == int(mvt)), None)
    if told:
        counts.update({"bars_told": told, "bars_missing": max(0, told - nbars),
                       "bars_extra": max(0, nbars - told), "missing_from": "told"})
    elif missing:
        if all(x[1] for x in missing):
            n = [sum(x[1][k] for x in missing) for k in range(3)]
            src = "told" if all(x[2] == "told" for x in missing) else "finder"
            counts.update({"bars_missing": n[0], "bars_missing_range": [n[1], n[2]],
                           "missing_from": src})
        else:
            counts.update({"bars_missing": None, "missing_from": "unknown",
                           "pages_uncounted": [first + x[0] - 1 for x in missing if not x[1]]})
    else:
        counts.update({"bars_missing": 0, "missing_from": "none"})
    if missing:
        counts["bars_after_too_low"] = "the bar numbers after PDF page(s) " + ", ".join(
            str(first + x[0] - 1) for x in missing) + " are too low by the bars missing there"
    if finder_pages:
        read_on = sum(len({r["bar"] for r in rows_by_page.get(p, [])}) for p in job_pages
                      if entries.get(first + p - 1, {}).get("bars_finder")
                      and rows_by_page.get(p))
        counts.update({"bars_finder": finder_total, "bars_score_on_surveyed": read_on,
                       "finder_pages": finder_pages,
                       # the spread of a system's staffs is wide where one staff is misread,
                       # so the test is on the most frequent count: off by more than 2 bars
                       # and 10 % (Requiem, 2 Dec 2026: 12 of 13 movements within that)
                       "finder_differs": abs(finder_total[0] - read_on) > max(2, 0.1 * read_on)})
    return entries, counts


def ledger(work, source, surveys=None):
    from . import work as W
    src = work["sources"][source]
    if "files" in src:
        n_pages = len(src["files"])
    else:
        n_pages = pdf_pages(os.path.join(work["_dir"], src["file"]))
    pages = defaultdict(list)                  # pdf page -> [(movement, entry)]
    movements = []
    for mvt in sorted(src["movements"], key=int):
        entries, counts = movement_ledger(work, source, mvt, surveys)
        movements.append(counts)
        for pdf, e in entries.items():
            pages[pdf].append(dict(e, movement=int(mvt)))
    for x in work.get("movements", []):
        if str(x["nr"]) in src["movements"]:
            continue
        reason = x.get("not_read") or "the source has no page range for this movement in the manifest"
        movements.append({"movement": x["nr"], "job": False, "reason": reason, "bars_score": 0,
                          "part_bars": 0, "part_bars_read": 0, "placeholders": 0, "marked": 0,
                          "bars_missing": x.get("bars"),
                          "missing_from": "told" if x.get("bars") else "unknown"})
    notes = {int(k): v for k, v in (src.get("page_notes") or {}).items()}
    result_pages = []
    outside = {"pages": 0, "pages_with_staffs": 0, "pages_surveyed": 0, "bars_finder": [0, 0, 0]}
    for pdf in range(1, (n_pages or max(pages, default=0)) + 1):
        claims = [e for e in pages.get(pdf, []) if e["status"] != "skip"]
        if not claims:
            reason = notes.get(pdf) or "outside every movement of the manifest"
            sv = (surveys or {}).get(f"pdf:{pdf}")
            entry = {"page": pdf, "status": "not read", "reason": reason, "movements": []}
            outside["pages"] += 1
            if sv is not None:
                outside["pages_surveyed"] += 1
                outside["pages_with_staffs"] += bool(sv.get("staves"))
                sb = survey_bars(sv)
                if sb:
                    outside["bars_finder"] = [a + b for a, b in zip(outside["bars_finder"], sb)]
                    entry["bars_finder"] = list(sb)
            if sv is not None and pdf not in notes:
                n = len(sv.get("staves", []))
                entry["reason"] += (": the finder sees no staff (title, text or empty page)" if not n
                                    else f": the finder sees {n} staffs, music the manifest does "
                                         "not take")
                entry["staffs_found"] = n
            result_pages.append(entry)
            continue
        worst = max(claims, key=lambda e: STATUS_ORDER[e["status"]])
        result_pages.append({"page": pdf, "status": worst["status"],
                             **({"reason": worst["reason"]} if worst.get("reason") else {}),
                             "movements": [{k: v for k, v in e.items()} for e in claims]})
    # a movement without a page range in this source lies on the pages outside every
    # movement, if anywhere: their bars as the finder counts them stand for its count
    counted_outside = outside["pages"] == outside["pages_surveyed"]
    for m in movements:
        if m.get("bars_missing") is None and m.get("reason", "").startswith("the source has no page range"):
            m["missing_from"] = ("on the pages outside every movement: see outside.bars_finder"
                                 if counted_outside else "unknown")
    summary = Counter(p["status"] for p in result_pages)
    reasons = Counter()
    for p in result_pages:
        if p["status"] == "not read":
            reasons[re.split(r"[:(;]", p["reason"])[0].strip()] += 1
    out = {"version": 1, "source": source, "work": work.get("work", {}).get("name"),
           "pages_total": len(result_pages), "pages_counted": n_pages is not None,
           "status": dict(sorted(summary.items())), "not_read_reasons": dict(sorted(reasons.items())),
           "movements": movements, "pages": result_pages, "outside": outside,
           "complete": all(m.get("bars_missing") is not None or m["missing_from"].startswith("on the pages outside")
                           for m in movements) and n_pages is not None}
    return out


def report(led):
    lines = [f"{led['work']}/{led['source']}: {led['pages_total']} pages: "
             + ", ".join(f"{k} {v}" for k, v in led["status"].items())]
    for k, v in led["not_read_reasons"].items():
        lines.append(f"  not read {v:3}: {k}")
    lines.append("  movement  bars  part-bars  read  placeholders  marked  missing (from)")
    for m in led["movements"]:
        miss = m.get("bars_missing")
        rng = m.get("bars_missing_range")
        miss_s = ("?" if miss is None else str(miss)) + (f" [{rng[0]}-{rng[1]}]" if rng and rng[0] != rng[1] else "")
        extra = ""
        if m.get("bars_finder"):
            f = m["bars_finder"]
            extra = (f"  finder {f[0]} [{f[1]}-{f[2]}] on {m['finder_pages']} pages vs "
                     f"{m['bars_score_on_surveyed']} read" + (" DIFFERS" if m["finder_differs"] else ""))
        lines.append(f"  {m['movement']:8}  {m['bars_score']:4}  {m['part_bars']:9}  "
                     f"{m['part_bars_read']:4}  {m['placeholders']:12}  {m['marked']:6}  "
                     f"{miss_s} ({m.get('missing_from')})"
                     + ("" if m.get("job") else f"  -- {m.get('reason', '')[:70]}") + extra)
    o = led.get("outside", {})
    if o.get("pages"):
        f = o["bars_finder"]
        lines.append(f"  outside every movement: {o['pages']} pages, {o['pages_surveyed']} surveyed, "
                     f"{o['pages_with_staffs']} with staffs, {f[0]} bars by the finder [{f[1]}-{f[2]}]")
    lines.append("  complete: " + ("yes, every page has a status and every movement a "
                                   "missing-bar count" if led["complete"] else "NO"))
    return "\n".join(lines)


def main(work, source, surveys=None, out=None):
    from . import work as W
    led = ledger(work, source, load_surveys(surveys))
    path = out or os.path.join(work["_dir"], "work", source, "ledger.json")
    _dump(led, path)
    print(report(led))
    print(path)
    return 0 if led["complete"] else 1
