"""draft: a work manifest drafted from the pages, for a person to confirm (R4).

usage: omrpipe draft --survey SURVEY.json --source NAME --file PDF [--dpi N] [--first N]
                     [--name WORK] [--ocr] --out DRAFT.json
       omrpipe confirm DRAFT.json [--set FIELD=VALUE ...] [--accept] [--write WORK.json]

A manifest (omrpipe/work.py) is written by hand today: sources, page ranges per movement,
staffs per system, clefs, keys, part names (about 50 min for a first movement, 30 for
each further one; log 30 Nov 2026). `draft` proposes all of it from the map reader's
survey of every page (partitur's e11c_survey.py: the staffs the detector's staff finder
sees, which of them form a system, and per staff the reader's clef, key, time and bars)
and, with --ocr, from Tesseract on the page (part names left of the first system, the
heading above it):

- pages: a page without staffs is no music (title, preface, text); it is listed under
  the source's "page_notes" with that reason;
- movements: a new one starts after a page without music, at a system that starts
  further right than the others (an indent), at a heading above the first system, after
  a final double barline, or where the number of staffs per system changes for good;
  a movement may start in the middle of a page (the page is then shared, "skip" marks
  the other movement's systems);
- staffs per system: the most frequent count over the movement's systems; a system
  with fewer staffs is matched to the full one by its clefs (from the bottom: piano and
  continuo staffs sit there), its other staffs left out (null);
- clef of every staff: the most frequent clef the reader reads there over the
  movement; key: the most frequent key over all its staffs; time: the most frequent
  time signature over its first system;
- part names: the OCR text left of each staff of the movement's first system, mapped to
  a part when it names one (Soprano, Violino I, Organo ...); else "P1", "P2" ... with
  the clef.

Every field carries a confidence in "_confidence" (the share of the evidence that agrees
with the value, and how much evidence there was), so a person looks at the unsure ones
first. `confirm` prints the draft on one screen, the unsure fields first; --set changes a
field (e.g. `--set movements.2.key=-1`, `--set sources.SRC.movements.2.pages=12,20`);
--accept with --write writes the manifest without the confidences (the fields a person
changed are listed under "confirmed_by_hand"). Deterministic (no clock, no random).
"""
import json
import os
import re
import subprocess
from collections import Counter

CONF_SURE = 0.8          # a field below this confidence is shown first by `confirm`

PART_NAMES = [            # (pattern on the OCR text, id, name, clef, staffs)
    (r"basso\s*continuo|continuo|b\.\s*c\.|cembalo|organo\s*e\s*bassi|bassi\b", "Bc", "Basso continuo", "F4", 1),
    (r"\b(sopr|soprano|sopran|canto|cantus|disc)", "S", "Soprano", "G2", 1),
    (r"\b(contralto|alto|alt|altus)\b", "A", "Alto", "G2", 1),
    (r"\b(tenore|tenor|ten\.?)\b", "T", "Tenore", "G2-8", 1),
    (r"\b(basso|bass|bassus)\b", "B", "Basso", "F4", 1),
    (r"viol\w*\s*(ii|2|il|ll|li)\b", "Vl2", "Violino II", "G2", 1),     # OCR reads II as IL
    (r"viol\w*\s*(i|1|l)\b", "Vl1", "Violino I", "G2", 1),
    (r"\bviola|\bvla\b|\bva\.", "Va", "Viola", "C3", 1),
    (r"violoncell|\bvc\.|cello", "Vc", "Violoncello", "F4", 1),
    (r"contrab|kontrab|\bcb\.", "Cb", "Contrabbasso", "F4", 1),
    (r"organ|orgel|\borg\b", "Org", "Organo", "F4", 1),
    (r"pian|klavier|\bpf\b", "Pf", "Pianoforte", "G2", 2),
    (r"tromb[ae]|tromp|trp|clarin", "Tr", "Tromba", "G2", 1),
    (r"timp|pauk", "Timp", "Timpani", "F4", 1),
    (r"oboe|hautb|\bob\.", "Ob", "Oboe", "G2", 1),
    (r"flaut|flöte|flute|\bfl\.", "Fl", "Flauto", "G2", 1),
    (r"fagott|bassoon|\bfg\.", "Fg", "Fagotto", "F4", 1),
    (r"corn[io]|horn|\bcor\.", "Cor", "Corno", "G2", 1),
    (r"clarinet|klarin|\bcl\.", "Cl", "Clarinetto", "G2", 1),
    (r"trombon|posaun|\btrb\.", "Trb", "Trombone", "C4", 1),
    (r"\bsolo\b", "Solo", "Solo", "G2", 1),
]


def _load(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _dump(obj, path):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, indent=1, sort_keys=True, ensure_ascii=False)
        f.write("\n")


def _mode(values):
    """(most frequent value, its share, number of values); ties go to the first seen."""
    vals = [v for v in values if v is not None]
    if not vals:
        return None, 0.0, 0
    c = Counter(vals)
    best = max(c.items(), key=lambda kv: (kv[1], -vals.index(kv[0])))
    return best[0], round(best[1] / len(vals), 3), len(vals)


def _conf(share, n, need=3):
    """A field's confidence: the share of the evidence that agrees, scaled down when there
    are fewer than `need` pieces of evidence."""
    return round(share * min(1.0, n / need), 3)


# ---------------------------------------------------------------- OCR

def _tesseract(img, psm=7, lang="deu+eng"):
    import io
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    env = dict(os.environ, OMP_THREAD_LIMIT="1")
    r = subprocess.run(["tesseract", "stdin", "stdout", "-l", lang, "--psm", str(psm), "tsv"],
                       input=buf.getvalue(), capture_output=True, env=env)
    words, confs = [], []
    for row in r.stdout.decode("utf-8", errors="replace").splitlines()[1:]:
        f = row.split("\t")
        if len(f) >= 12 and f[0] == "5" and f[11].strip():
            try:
                c = float(f[10])
            except ValueError:
                c = -1
            if c >= 30:
                words.append(f[11].strip())
                confs.append(c)
    return " ".join(words), (sum(confs) / len(confs) / 100 if confs else 0.0)


def ocr_labels(page):
    """The text left of every staff of the page's first system: [(text, conf)]."""
    from PIL import Image
    if not page.get("staves") or not page.get("systems"):
        return []
    im = Image.open(page["image"]).convert("L")
    sp = page["sp"]
    out = []
    first = page["systems"][0]
    left = min(page["staves"][i]["x0"] for i in first)
    for i in first:
        st = page["staves"][i]
        x1 = int(left - 0.6 * sp)
        if x1 < 3 * sp:
            out.append(("", 0.0))
            continue
        box = (0, max(0, int(st["y"] - 3 * sp)), x1, int(st["y"] + 3 * sp))
        crop = im.crop(box)
        scale = max(1.0, 32.0 / sp)            # capitals of ~30 px
        if scale > 1:
            crop = crop.resize((int(crop.width * scale), int(crop.height * scale)))
        out.append(_tesseract(crop, psm=6))
    return out


def ocr_heading(page):
    """The text above the first staff (a movement or work title): (text, conf)."""
    from PIL import Image
    if not page.get("staves"):
        return "", 0.0
    im = Image.open(page["image"]).convert("L")
    sp = page["sp"]
    top = int(min(s["y"] for s in page["staves"]) - 4 * sp)
    if top < 2 * sp:
        return "", 0.0
    return _tesseract(im.crop((0, 0, im.width, top)), psm=6)


def name_part(text):
    """(id, name, clef, staffs) for an OCR label, None if it names no known part."""
    t = text.lower()
    for pat, pid, name, clef, n in PART_NAMES:
        if re.search(pat, t):
            return pid, name, clef, n
    return None


# ---------------------------------------------------------------- systems

def _sys_clefs(page, system):
    return [page["staves"][i].get("clef") for i in system]


def match_system(clefs, full):
    """Which staffs of the full system a shorter system holds, by their clefs: the
    alignment that keeps the most equal clefs, ties to the bottom (piano and continuo
    staffs sit at the bottom of a system and play throughout). Returns (indexes into
    the full system, share of equal clefs)."""
    n, m = len(clefs), len(full)
    if n >= m:
        return list(range(m)), 1.0 if n == m else 0.0
    best = None
    # every increasing choice of n out of m is too many for big systems; DP on equal clefs
    import functools

    @functools.lru_cache(maxsize=None)
    def go(i, j):
        if i == n:
            return (0, ())
        if m - j < n - i:
            return (-1, None)
        # take full[j] for clefs[i], or skip full[j]
        a = go(i + 1, j + 1)
        take = (a[0] + (clefs[i] == full[j]) if a[1] is not None else -1, ((j,) + a[1]) if a[1] is not None else None)
        b = go(i, j + 1)
        # prefer the later (lower) staff on ties: skipping first moves the choice down
        if b[1] is not None and b[0] >= take[0]:
            return b
        return take
    score, idx = go(0, 0)
    best = list(idx)
    return best, round(score / n, 3) if n else 0.0


# ---------------------------------------------------------------- the draft

def segment(pages, ocr=False):
    """Movement starts: [(page index, system index, evidence list, confidence)]."""
    starts = []
    # the first system's left end against pages of the same parity nearby (recto and verso
    # have other margins): a movement's first system is indented
    lefts = {}
    for k, pg in enumerate(pages):
        info = pg.get("system_info") or []
        if info and pg.get("staves"):
            lefts[k] = info[0].get("left")
    page_indent = {}
    for k, x in lefts.items():
        near = [lefts[j] for j in range(k - 8, k + 9) if j != k and j in lefts and (j - k) % 2 == 0
                and lefts[j] is not None]
        if x is not None and len(near) >= 2:
            page_indent[k] = x - sorted(near)[len(near) // 2] > 3 * pages[k].get("sp", 20)
    prev_music = False
    prev_double = False
    prev_count = None
    for k, pg in enumerate(pages):
        music = len(pg.get("staves", [])) >= 1 and not pg.get("empty")
        if not music:
            prev_music = False
            continue
        info = pg.get("system_info") or [{"indent": pg.get("indent") and j == 0,
                                          "double_end": pg.get("final_double") and j == len(pg["systems"]) - 1}
                                         for j in range(len(pg["systems"]))]
        counts = [len(s) for s in pg["systems"]]
        for j, sysinfo in enumerate(info):
            ev = []
            if j == 0 and not prev_music:
                ev.append(("after a page without music" if k else "first page with music", 1.0))
            if sysinfo.get("indent") or (j == 0 and page_indent.get(k)):
                ev.append(("indented system", 0.6))
            # text above the first system: a heading (Requiem, 2 Dec 2026: 0.013-0.022 of the
            # strip's pixels on 12 of 13 movement starts, 0.001-0.005 on other pages)
            ti = pg.get("title_ink", 0) if j == 0 else 0
            if ti >= 0.010:
                ev.append(("heading above the first system", 0.6))
            elif ti >= 0.005:
                ev.append(("text above the first system", 0.3))
            if prev_double:
                ev.append(("double barline before", 0.35))
            c = counts[j]
            if prev_count is not None and c != prev_count and c > 1:
                ev.append((f"{prev_count} -> {c} staffs per system", 0.2))
            score = sum(w for _e, w in ev)
            if score >= 0.6 or (k == 0 and j == 0) or (j == 0 and not prev_music):
                starts.append((k, j, [e for e, _w in ev], round(min(1.0, score), 3)))
            prev_double = bool(sysinfo.get("double_end"))
            if c > 1:
                prev_count = c
        prev_music = True
    return starts


def draft(survey, source, pdf, dpi=None, first_page=1, work_name=None, ocr=False):
    pages = survey["pages"]
    starts = segment(pages)
    page_no = lambda k: first_page + k                        # noqa: E731
    notes, conf = {}, {}
    for k, pg in enumerate(pages):
        if not pg.get("staves") or pg.get("empty"):
            notes[str(page_no(k))] = ("no staffs found: title, text or empty page"
                                      if pg.get("ink", 0) < 0.05 else "no staffs found")
    movements, src_movements, parts = [], {}, []
    part_index = {}
    layouts = {}                       # staffs per system -> (part ids, name confidences)

    def part_for(label, clef, pos, used):
        """A part id for a staff: by its OCR label (the same part in every movement that
        names it; a second staff of that name in one system gets "2", "3" ...), else by
        position in the system."""
        named = name_part(label) if label else None
        if named:
            pid, name, dclef, _n = named
            base, k = pid, 2
            while pid in used:
                pid = f"{base}{k}"
                k += 1
        else:
            pid, name = f"P{pos + 1}", label or f"staff {pos + 1}"
            if pid in part_index and part_index[pid]["clef"] != clef:
                pid = f"P{pos + 1}{(clef or 'x').replace('-8', '8')}"    # another clef: another part
        if pid not in part_index:
            part_index[pid] = {"id": pid, "name": name, "clef": clef, "_pos": pos}
            parts.append(part_index[pid])
        return pid, bool(named)

    for mi, (k0, j0, evidence, sconf) in enumerate(starts, 1):
        k1, j1 = (starts[mi][0], starts[mi][1]) if mi < len(starts) else (len(pages), 0)
        # the systems of this movement: (page index, system index)
        systems = []
        for k in range(k0, min(k1 + 1, len(pages))):
            pg = pages[k]
            for j, s in enumerate(pg.get("systems", [])):
                if (k, j) < (k0, j0) or (k, j) >= (k1, j1):
                    continue
                systems.append((k, j))
        if not systems:
            continue
        counts = [len(pages[k]["systems"][j]) for k, j in systems]
        nstaff, share, n = _mode(counts)
        full = [(k, j) for k, j in systems if len(pages[k]["systems"][j]) == nstaff]
        clefs = []
        for pos in range(nstaff):
            c, s_, n_ = _mode([pages[k]["staves"][pages[k]["systems"][j][pos]].get("clef") for k, j in full])
            clefs.append((c, _conf(s_, n_)))
        keys = [pages[k]["staves"][i].get("key") for k, j in systems for i in pages[k]["systems"][j]
                if pages[k]["staves"][i].get("notes")]
        key, kshare, kn = _mode(keys)
        k_first, j_first = systems[0]
        times = [pages[k_first]["staves"][i].get("time") for i in pages[k_first]["systems"][j_first]]
        time, tshare, tn = _mode(times)
        # part names from the first full system of the movement
        labels = [("", 0.0)] * nstaff
        if ocr:
            kf, jf = full[0]
            pg = pages[kf]
            if jf == 0:
                got = ocr_labels(pg)
                if len(got) == nstaff:
                    labels = got
        staves, name_conf = [], []
        # a staff whose label names no part keeps the part of the same staff in the last
        # movement with as many staffs (names are printed in full on the first system only)
        before = layouts.get(nstaff)
        for pos in range(nstaff):
            if before and not name_part(labels[pos][0] or ""):
                staves.append(before[0][pos])
                name_conf.append(before[1][pos])
                continue
            pid, named = part_for(labels[pos][0], clefs[pos][0], pos, set(staves))
            staves.append(pid)
            name_conf.append(round(labels[pos][1], 3) if named else 0.0)
        layouts[nstaff] = (list(staves), list(name_conf))
        # pages and systems per page
        pnums = sorted({k for k, _j in systems})
        per_page = Counter(k for k, _j in systems)
        sys_default, sd_share, sd_n = _mode([per_page[k] for k in pnums])
        mv = {"pages": [page_no(pnums[0]), page_no(pnums[-1])], "staves": staves,
              "systems_default": sys_default}
        # a page shared with another movement is described by page_staves ("skip")
        exceptions = {str(page_no(k)): per_page[k] for k in pnums
                      if per_page[k] != sys_default and per_page[k] == len(pages[k]["systems"])}
        if exceptions:
            mv["systems"] = exceptions
        page_staves, match_conf = {}, []
        for k in pnums:
            mine = [j for kk, j in systems if kk == k]
            allsys = pages[k].get("systems", [])
            odd = any(len(allsys[j]) != nstaff for j in mine) or len(mine) != len(allsys)
            if not odd:
                continue
            spec = []
            full_clefs = [c for c, _ in clefs]
            for j, s in enumerate(allsys):
                if j not in mine:
                    spec.append("skip")
                    continue
                if len(s) == nstaff:
                    spec.append(list(staves))
                    continue
                idx, q = match_system(_sys_clefs(pages[k], s), full_clefs)
                match_conf.append(q)
                spec.append([staves[i] if i < len(staves) else None for i in idx][:len(s)]
                            + [None] * max(0, len(s) - len(idx)))
            page_staves[str(page_no(k))] = spec
        if page_staves:
            mv["page_staves"] = page_staves
        bars = sum(pages[k]["system_bars"][j] or 0 for k, j in systems)
        lo = sum((pages[k]["system_bars_spread"][j] or [0, 0])[0] for k, j in systems)
        hi = sum((pages[k]["system_bars_spread"][j] or [0, 0])[1] for k, j in systems)
        mv["bars_finder"] = [bars, lo, hi]
        src_movements[str(mi)] = mv
        title = ""
        if ocr and j0 == 0:
            title, _tc = ocr_heading(pages[k0])
        movements.append({"nr": mi, "title": title[:80] or f"movement {mi}",
                          **({"key": key} if key is not None else {}),
                          **({"time": time} if time else {})})
        conf[f"movements.{mi}"] = {
            "start": sconf, "start_evidence": evidence,
            "key": _conf(kshare, kn, 6), "time": _conf(tshare, tn),
            "staves_per_system": _conf(share, n),
            "clefs": [c for _c, c in clefs],
            "part_names": name_conf,
            "page_staves": round(min(match_conf), 3) if match_conf else None,
            "systems_default": _conf(sd_share, sd_n, 2)}
    for p in parts:
        del p["_pos"]
    kind = "scan"
    try:
        out = subprocess.run(["pdffonts", pdf], capture_output=True, text=True).stdout
        if len(out.splitlines()) > 2:
            kind = "born-digital"
    except OSError:
        pass
    src = {"file": os.path.basename(pdf), "kind": kind, "what": "drafted by omrpipe draft",
           "language": "none", "movements": src_movements, "page_notes": notes}
    if dpi:
        src["dpi"] = dpi
    name = work_name or os.path.splitext(os.path.basename(pdf))[0]
    return {"version": 1, "work": {"name": name, "title": name}, "parts": parts,
            "movements": movements, "sources": {source: src},
            "_confidence": conf,
            "_draft": {"survey_detector": survey.get("detector_sha256", "")[:16],
                       "survey_model": survey.get("model_sha256", "")[:16],
                       "pages": len(pages), "first_page": first_page,
                       "movements_found": len(movements), "ocr": bool(ocr)}}


# ---------------------------------------------------------------- confirm

def _fields(d):
    """[(path, value, confidence)] of the fields a person confirms."""
    out = []
    conf = d.get("_confidence", {})
    for m in d["movements"]:
        c = conf.get(f"movements.{m['nr']}", {})
        for src, s in d["sources"].items():
            mv = s["movements"].get(str(m["nr"]))
            if not mv:
                continue
            out.append((f"sources.{src}.movements.{m['nr']}.pages", mv["pages"], c.get("start", 1.0)))
            out.append((f"sources.{src}.movements.{m['nr']}.staves", mv["staves"], c.get("staves_per_system", 1.0)))
            if "page_staves" in mv:
                out.append((f"sources.{src}.movements.{m['nr']}.page_staves", mv["page_staves"],
                            c.get("page_staves") or 0.0))
        out.append((f"movements.{m['nr']}.key", m.get("key"), c.get("key", 0.0)))
        out.append((f"movements.{m['nr']}.time", m.get("time"), c.get("time", 0.0)))
        for pos, cc in enumerate(c.get("clefs", [])):
            out.append((f"movements.{m['nr']}.clef.{pos + 1}", None, cc))
    return out


def _set(d, path, value):
    try:
        value = json.loads(value)
    except ValueError:
        if "," in value:
            value = [json.loads(v) if re.fullmatch(r"-?\d+", v) else v for v in value.split(",")]
    keys = path.split(".")
    obj = d
    if keys[0] == "movements":
        obj = next(m for m in d["movements"] if m["nr"] == int(keys[1]))
        keys = keys[2:]
    elif keys[0] == "parts":
        obj = next(p for p in d["parts"] if p["id"] == keys[1])
        keys = keys[2:]
    for k in keys[:-1]:
        obj = obj.setdefault(k, {})
    obj[keys[-1]] = value


def confirm(path, sets=(), accept=False, write=None):
    d = _load(path)
    for item in sets:
        field, value = item.split("=", 1)
        _set(d, field, value)
        d.setdefault("confirmed_by_hand", []).append(field)
    if sets:
        _dump(d, path)
    fields = _fields(d)
    unsure = [f for f in fields if f[2] is not None and f[2] < CONF_SURE and not f[0].endswith(tuple(
        "clef.%d" % i for i in range(1, 99)))]
    print(f"{path}: {len(d['movements'])} movements, {len(d['parts'])} parts "
          f"({', '.join(p['id'] + ' ' + str(p.get('clef')) for p in d['parts'])})")
    for src, s in d["sources"].items():
        notes = s.get("page_notes", {})
        if notes:
            print(f"  {src}: pages without music: {', '.join(sorted(notes, key=int))}")
        for nr, mv in sorted(s["movements"].items(), key=lambda kv: int(kv[0])):
            m = next(x for x in d["movements"] if x["nr"] == int(nr))
            c = d.get("_confidence", {}).get(f"movements.{nr}", {})
            print(f"  m{nr:>2} p{mv['pages'][0]}-{mv['pages'][1]} key {m.get('key')} time {m.get('time')} "
                  f"{len(mv['staves'])} staffs x {mv['systems_default']} {mv['staves']} "
                  f"bars~{mv.get('bars_finder', ['?'])[0]}  start: {', '.join(c.get('start_evidence', []))}")
    print(f"  {len(unsure)} field(s) below {CONF_SURE} -- look at these first:")
    for f, v, c in sorted(unsure, key=lambda x: x[2]):
        print(f"    {c:.2f}  {f} = {json.dumps(v, ensure_ascii=False)[:100]}")
    if accept:
        out = {k: v for k, v in d.items() if not k.startswith("_")}
        for s in out["sources"].values():
            for mv in s["movements"].values():
                mv.pop("bars_finder", None)
        _dump(out, write or os.path.splitext(path)[0] + ".work.json")
        print("written:", write or os.path.splitext(path)[0] + ".work.json")
    return 0


def main(a):
    if a.cmd == "draft":
        survey = _load(a.survey)
        d = draft(survey, a.source, a.file, a.dpi, a.first, a.name, a.ocr)
        _dump(d, a.out)
        return confirm(a.out)
    return confirm(a.draft, a.set or (), a.accept, a.write)
