"""carry: clef and key carried across systems and pages where a print does not repeat them.

usage: omrpipe carry --job DIR          (after the pages are read, before assemble)

Old prints leave clef and key signature out on later systems (Breitkopf 1812, Mozart
K. 626: printed on some systems only). homr reads one page at a time: inside a page a
line that surely prints no clef continues the clef and key of its voice's earlier line
(homr/clef_key_model.py), at the top of a page it has nothing to continue and reads the
line as the transformer guesses, mostly with key 0. On that print 196 of 1,523 bars the
vote accepted were wrong, 166 of them by the missing key (25 Dec 2026).

This stage looks at the pages of the job in reading order, by what homr --line-starts
wrote into each layout file (per staff "start": what its clef/key model read at the
line's start, and the clefs and key signatures the reading has within the line), and
decides for every line that surely prints no clef where its clef and key come from.

The rule, for one line without clef: go back system by system, on the same staff of the
system (counted from the top), across page breaks, until a system prints the clef. That
clef holds, with the key signature printed with it (a key signature printed without
clef on the line itself or on a line on the way wins). Nothing is carried, and the line
is "none", where on the way back
  - a system has another number of staffs, or the staff is half of a grand staff,
  - a page of the job has no staffs (or no layout with line starts),
  - the reading claims a clef inside a system (so what the system ends with is not
    what it starts with; a second clef right after the first counts),
  - the reading claims a key signature inside a system (unless a key signature
    printed nearer to the line already settled the key),
  - the model is not sure whether a system prints a clef, or the system that prints
    the clef is itself in doubt (below),
  - the clef found is one the readers cannot write, or its key is not sure: the model
    must be sure of it, and where the key stands against the other staffs of its system
    (a transposing instrument, or a misreading) the reading itself must start with the
    same key,
  - no clef is found within MAX_BACK systems, or the job begins without one,
  - the line, or a line without clef on the way, starts more than FAR staff spaces right of
    the page's staff edge: homr found the staff only from there on, so its clef stands
    further left, unseen, and the line above is mostly another instrument (Beethoven 9 in
    an edition with up to 40 staffs a page: 32 of 60 accepted bars on such lines wrong,
    29 Dec 2026).
"carried" has a confidence: the weakest of the model's probabilities on the way (no clef
on each line passed, clef and key at the source).

A line that prints a clef is marked "doubt" where its reading does not stand on that
clef: the model's best reading and the clef the reading starts with differ (the model is
unsure, says "none" below its threshold, or was overruled by the voice's other lines),
or the reading has a second clef that repeats the one in effect (a clef change it did
not get; on that print: an F clef followed by a C clef of the old shape).  One exception
to the first case: a line whose clef homr withheld because its second clef model read
another one (--clef-key-second, "against_second" in the line start) gets no mark where
the reading starts with the clef that second model surely read (clef_p >= SURE).

It writes
  out/carry.json   {"version": 1, "pages": [{"page", "take", "image", "carry_in": file |
                   null, "systems": [[mark | null per staff], ...]}], "reread": [page
                   numbers], "counts": {...}}; mark = {"state": "carried", "clef", "key",
                   "conf", "systems_back", "from": {"page", "image", "system", "staff"}}
                   or {"state": "none", "why"} or {"state": "doubt", "why", "clef", ...};
                   null: the line prints its clef and is read with it.
  page/NAME.carry.json   per page whose first system continues the page before: what homr
                   --carry-in takes ({"version": 1, "units": [{"clef", "key", "conf",
                   "from"} | null per staff of the first system]}).
"reread" names the pages whose reading does not yet use their carry-in file: read them
again with `homr ... --line-starts --carry-in page/NAME.carry.json`, then run this stage
once more (it then lists none) and assemble. The marks do not depend on the second
reading: they come from the model's readings at the line starts, which stay.
A page with several takes: the first take with a layout stands for the page where a later
page looks back, and every further take with line starts has its own entry in "pages",
its own carry-in file and, where its reading does not use it yet, its image in
"reread_images" (the images to read again, all takes), since assemble takes the take
into the score that the reader doubts least.
The service does all of that with `[server] carry = yes` (omrsvc/jobs.py: homr gets
--line-starts, the pages named are read again within the stage "read"); without line
starts in the layouts this stage writes nothing and the job is as it always was.

assemble puts the mark of a bar's line into out/manifest.json ("start" of the bar, only
on marked lines, so the manifest of a print that repeats its clefs is unchanged).
The map readers (inkmap-omr reader_job) turn a "carried" staff into pitches with the
carried clef and key, all of them the same, and leave every bar of a "none" line ("no
clef/key at system start") and of a "doubt" line ("clef at system start in doubt") open:
what five readers agree on under a guessed clef or key is not a confirmation.
Deterministic: the same layouts give the same files.
"""
import json
import os
import statistics
import sys

SURE = 0.98            # the clef/key model's probability that counts as sure (homr's CLEF_SURE / KEY_SURE)
MAX_BACK = 60          # systems to go back for a printed clef
READABLE = ("G2", "F4", "C1", "C3", "C4")   # clefs the map readers write (reader_job CLEF)
FAR = 8                # staff spaces right of the page's staff edge from which a line is a piece of a staff
NO_START = "no clef/key at system start"


def _far_from(layout):
    """The x from which a line of the page starts far right: FAR staff spaces (the page's
    median) right of the page's staff edge (the 10th percentile of the staffs' left ends, so
    that one staff found too far left does not move it). None: a layout without staff lines."""
    staffs = [t for system in layout["systems"] for t in system["staffs"] if t.get("lines")]
    if not staffs:
        return None
    left = sorted(t["lines"][0][0][0] for t in staffs)
    return left[len(left) // 10] + FAR * statistics.median(t["space"] for t in staffs)


def _lines(layout):
    """[[start per staff] per system] of a layout, or None where it has no line starts."""
    if not layout or not layout.get("systems"):
        return None
    out = []
    far = _far_from(layout)
    for system in layout["systems"]:
        row = []
        for staff in system["staffs"]:
            start = staff.get("start")
            if start is None:
                return None
            row.append(dict(start, grand=bool(staff.get("grand")), unit=staff.get("unit"),
                            far=bool(staff.get("lines")) and staff["lines"][0][0][0] > far))
        out.append(row)
    return out


def _kind(start):
    """printed / none / unsure: what the model says about the clef at the line's start."""
    read = start.get("read") or {}
    if start.get("state") in ("none", "continued", "carried"):
        return "none"
    if start.get("state") == "printed" and read.get("clef") not in (None, "none") and \
            read.get("clef_p", 0) >= SURE:
        return "printed"
    return "unsure"


def _own_key(start):
    """The key signature a line without clef prints itself, or None (homr: a sure one
    other than 0 that does not stand against its system)."""
    read = start.get("read") or {}
    if read.get("key") and read.get("key_p", 0) >= SURE and not start.get("key_against_system"):
        return read["key"]
    return None


def doubt(start):
    """The mark of a line that prints a clef (as far as the model sees) whose reading does
    not stand on that clef, or None.  Two cases, both seen on req-bh (25 Dec 2026):
    the clef model's best reading and the clef the line's reading starts with differ (the
    model is not sure, says "none", or was overruled), and a second clef inside the line that
    repeats the one in effect - a print does not do that, so there is a clef change the
    reading did not get (an F clef followed by a C clef of the old shape).  Lines whose clef
    the user gave, grand staffs and lines no model read get no mark.
    A line whose clef homr withheld because its second clef model read another one
    (homr --clef-key-second: "against_second") starts with the transformer's own clef; where
    that is the clef the second model read and that model is sure of it ("read": "second",
    clef_p >= SURE), the reading stands on a clef a model surely read at the line's start
    and the line gets no mark for it (Novello vocal scores, 27 Dec 2026: the first model
    reads the old English F clef as C3, the second model and the transformer read F4).
    Nothing is carried from such a line: its state is "unsure"."""
    if start.get("grand") or start.get("state") not in ("printed", "unsure"):
        return None
    read = start.get("read") or {}
    top, used = read.get("clef"), start.get("clef")
    second = read.get("second") or {}
    if start.get("against_second") and used is not None and second.get("clef") == used \
            and second.get("clef_p", 0) >= SURE:
        top = used
    if top != used:
        return {"state": "doubt", "why": "the clef model and the reading differ at the line's start",
                "read": top, "conf": read.get("clef_p"), "clef": used}
    chain = [used] + list(start.get("clefs_inside") or [])
    for before, after in zip(chain, chain[1:]):
        if before == after:
            return {"state": "doubt", "why": "a clef inside the line repeats the one in effect",
                    "clef": used}
    return None


def resolve(pages, p, s, j):
    """The mark of line (page index p, system s, staff j), a line without clef.
    pages: [{"page", "image", "lines": [[start]] | None}] in reading order."""
    line = pages[p]["lines"][s][j]
    conf = (line.get("read") or {}).get("clef_p", 0.0)
    key = _own_key(line)
    if key is not None:
        conf = min(conf, line["read"]["key_p"])
    cp, cs = p, s

    def none(why):
        return {"state": "none", "why": why}

    if line["grand"]:
        return none("a grand staff")
    if line.get("far"):
        return none("the line starts far right of the page's staff edge")
    for back in range(1, MAX_BACK + 1):
        if cs > 0:
            pp, ps = cp, cs - 1
        elif cp == 0:
            return none("the job begins without a clef on this staff")
        else:
            pp = cp - 1
            if not pages[pp]["lines"]:
                return none("a page without staffs lies in between")
            ps = len(pages[pp]["lines"]) - 1
        row = pages[pp]["lines"][ps]
        if len(row) != len(pages[cp]["lines"][cs]):
            return none("another number of staffs on the way back")
        prev = row[j]
        if prev["grand"]:
            return none("a grand staff")
        if prev.get("clefs_inside"):
            return none("the reading claims a clef change inside a system on the way back")
        if key is None and prev.get("keys_inside"):
            return none("the reading claims a key change inside a system on the way back")
        kind = _kind(prev)
        if kind == "none" and prev.get("far"):
            return none("a line that starts far right of the page's staff edge lies in between")
        read = prev.get("read") or {}
        if kind == "printed" and doubt(prev):
            return none("the reading of the system that prints the clef does not stand on that clef")
        if kind == "unsure":
            return none("a system whose clef reading is not sure lies in between")
        if kind == "printed":
            clef = read["clef"]
            if clef not in READABLE:
                return none(f"the clef {clef} is not one the readers write")
            if key is None:
                written = prev.get("key") or 0
                if read.get("key_p", 0) < SURE or (prev.get("key_against_system")
                                                    and read.get("key") != written):
                    return none("the key at the system that prints the clef is not sure")
                key = read["key"]
                conf = min(conf, read["key_p"])
            conf = min(conf, read["clef_p"])
            return {"state": "carried", "clef": clef, "key": key, "conf": round(conf, 4),
                    "systems_back": back,
                    "from": {"page": pages[pp]["page"], "image": pages[pp]["image"],
                             "system": ps, "staff": j}}
        conf = min(conf, read.get("clef_p", 0.0))
        if key is None:
            key = _own_key(prev)
            if key is not None:
                conf = min(conf, read["key_p"])
        cp, cs = pp, ps
    return none(f"no system with a printed clef within {MAX_BACK} systems")


def page_marks(pages, p):
    """[[mark | None per staff] per system] of page p ([] for a page without line starts)."""
    return [[resolve(pages, p, s, j) if _kind(start) == "none" else doubt(start)
             for j, start in enumerate(row)] for s, row in enumerate(pages[p]["lines"] or [])]


def marks(pages):
    """Per page [[mark | None per staff] per system] ([] for a page without line starts)."""
    return [page_marks(pages, p) for p in range(len(pages))]


def carry_in(page, rows):
    """What homr --carry-in takes for a page: per unit of its first system (a grand staff
    is one unit) the clef and key carried from the page before, None where the line
    prints its clef, continues nothing or is a grand staff. None: nothing to carry."""
    if not rows:
        return None
    units = {}
    for start, mark in zip(page["lines"][0], rows[0]):
        entry = None
        if mark and mark["state"] == "carried" and mark["from"]["page"] != page["page"]:
            entry = {"clef": mark["clef"], "key": mark["key"], "conf": mark["conf"],
                     "from": mark["from"]}
        units.setdefault(start["unit"], []).append(entry)
    entries = [units[u][0] if len(units[u]) == 1 else None for u in sorted(units)]
    return {"version": 1, "units": entries} if any(entries) else None


def _uses(page, given):
    """Does the page's reading already use this carry-in? homr marks the lines "carried" and
    its reading starts with the clef and key given; a reading made with another carry-in
    (the page before has changed since) does not count."""
    first = page["lines"][0]
    by_unit = {start["unit"]: start for start in first}
    return all(entry is None or (by_unit[u].get("state") == "carried"
                                 and (by_unit[u].get("clef"), by_unit[u].get("key")) == (entry["clef"], entry["key"]))
               for u, entry in zip(sorted(by_unit), given["units"]))


def job_pages(job_dir):
    """The pages of a job in reading order with their layouts' line starts (the first
    take with a layout; a page without one has lines None). "others": the page's further
    takes that have line starts: assemble may take any of them into the score, so each
    gets its own marks and carry-in, as if it stood in the first take's place."""
    with open(os.path.join(job_dir, "job.json"), encoding="utf-8") as f:
        job = json.load(f)

    def lines_of(take):
        if not take.get("layout"):
            return None
        try:
            with open(os.path.join(job_dir, take["layout"]), encoding="utf-8") as f:
                return _lines(json.load(f))
        except (OSError, ValueError):
            return None
    pages = []
    for page in job["pages"]:
        read = [(t, lines_of(t)) for t in page.get("takes", [])]
        # the page's place in the chain: its first take with line starts, else the first
        # with a layout (a page without staffs), else the first
        take = next((t for t, lines in read if lines), None) or \
            next((t for t, _lines in read if t.get("layout")), None) or next((t for t, _lines in read), {})
        entry = lambda t, lines: {"page": page["page"], "take": t.get("take"), "image": t.get("image"),
                                  "layout": t.get("layout"), "lines": lines}
        pages.append(dict(entry(take, next((lines for t, lines in read if t is take), None)),
                          others=[entry(t, lines) for t, lines in read if lines and t is not take]))
    return pages


def carry_file(page):
    """The page's carry-in file, relative to the job directory."""
    base = page["layout"][:-len(".layout.json")] if (page["layout"] or "").endswith(".layout.json") \
        else os.path.splitext(page["image"])[0]
    return base + ".carry.json"


def _dump(path, data):
    text = json.dumps(data, indent=1, sort_keys=True) + "\n"
    try:
        with open(path, encoding="utf-8") as f:
            if f.read() == text:
                return
    except OSError:
        pass
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def plan(pages):
    """(what out/carry.json says, {carry-in file: content}) for the pages of a job."""
    all_marks = marks(pages)
    files, out_pages, reread, images = {}, [], [], []
    counts = {"lines": 0, "printed_or_unsure": 0, "carried": 0, "carried_across_pages": 0, "none": 0,
              "doubt": 0}
    why = {}
    takes = []                                   # (page as marks() takes it, its marks, counted)
    for i, (page, rows) in enumerate(zip(pages, all_marks)):
        takes.append((page, rows, True))
        for other in page.get("others", ()):     # a further take, in the place of the first
            takes.append((other, page_marks(pages[:i] + [other] + pages[i + 1:], i), False))
    for page, rows, counted in takes:
        given = carry_in(page, rows)
        name = None
        if given:
            name = carry_file(page)
            files[name] = given
            if not _uses(page, given):
                images.append(page["image"])
                if page["page"] not in reread:
                    reread.append(page["page"])
        for row in rows if counted else ():
            for mark in row:
                counts["lines"] += 1
                if mark is None:
                    counts["printed_or_unsure"] += 1
                elif mark["state"] == "carried":
                    counts["carried"] += 1
                    counts["carried_across_pages"] += mark["from"]["page"] != page["page"]
                else:
                    counts[mark["state"]] += 1
                    why[mark["why"]] = why.get(mark["why"], 0) + 1
        out_pages.append({"page": page["page"], "take": page["take"], "image": page["image"],
                          "carry_in": name, "systems": rows})
    counts["none_why"] = dict(sorted(why.items()))       # of the lines marked none or doubt
    return {"version": 1, "pages": out_pages, "reread": reread, "reread_images": images,
            "counts": counts}, files


def load(job_dir):
    """{(page, take): [[mark | None]]} of out/carry.json, {} without the file."""
    try:
        with open(os.path.join(job_dir, "out", "carry.json"), encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    return {(p["page"], p["take"]): p["systems"] for p in data.get("pages", [])}


def run(job_dir):
    """Write the job's carry files; returns what out/carry.json says (None: no layout of the
    job has line starts, nothing written)."""
    pages = job_pages(job_dir)
    if not any(p["lines"] for p in pages):
        return None
    out, files = plan(pages)
    for name, given in sorted(files.items()):
        _dump(os.path.join(job_dir, name), given)
    _dump(os.path.join(job_dir, "out", "carry.json"), out)
    return out


def main(job_dir):
    out = run(job_dir)
    if out is None:
        print("carry: no layout of the job has line starts (homr --line-starts); nothing carried",
              file=sys.stderr)
        return 0
    c = out["counts"]
    print(f"carry: {c['lines']} lines, {c['carried']} continue a clef from an earlier system "
          f"({c['carried_across_pages']} across a page break), {c['none']} have none; "
          f"{len(out['reread'])} pages to read again with their carry-in"
          + (": " + " ".join(str(n) for n in out["reread"]) if out["reread"] else ""))
    return 0
