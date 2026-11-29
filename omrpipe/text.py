"""text: read what is printed around the staffs of a page.

usage: omrpipe text PAGE.png [--lang deu] [--ink-mask]

Reads PAGE.layout.json (the staff lines homr found) and, with --ink-mask, PAGE.ink.png
(homr's mask of music ink), and writes PAGE.text.json:

  {"bands": [{"system": 0, "staff": 0,            the text below this staff of this system
              "box": [x0, y0, x1, y1],
              "lines": [{"verse": 1, "numbered": true, "y": 880, "conf": 91,
                         "words": [{"text": "Tha-rau", "x0": 961, "x1": 1401, "conf": 93,
                                    "height": 40, "gaps": [[1180, 3.3]]}]}]}],
   "header": [{"y": 130, "height": 61, "x0": 600, "x1": 1900, "text": "...", "conf": 80}],
   "labels": [{"system": 0, "staff": 0, "text": "Sopran Alt"}],
   "lang": "deu", "reader": "tesseract 5.5.4"}

All positions are pixels of the page image. `gaps` are the blank gaps inside a word
(x of the middle, width): where the reader ran two words together the gap between
them is still there, wider than the gaps between letters. A band is the strip below a staff, down to
the next staff or system; it is straightened along the staff line above it before
reading, so that text lines are level. With --ink-mask the music ink in it is painted
out where the mask says so; that is off by default, because on the one page with a
lyric truth it gains nothing (794 of 803 letters with the mask, 796 without; the mask
as it comes, not widened by two pixels, leaves rims of strokes and gives 748). Text is read once, by one reader: everything this stage finds is passed
on as read, and the review list says that it is not cross-checked.
"""
import json
import os
import re
import subprocess
import sys

SCALE = 1.5                     # Tesseract likes capitals of 30 px and more
MIN_WORDS, MIN_LETTERS, MIN_CONF = 2, 6, 40
LANGS = re.compile(r"[a-z_]{3,12}(\+[a-z_]{3,12}){0,3}")


def _line_y(line, xs):
    import numpy as np
    return np.interp(xs, [p[0] for p in line], [p[1] for p in line])


def _ocr(image, lang, psm=6):
    """Tesseract on a PIL image -> list of lines, each a list of
    (text, x0, y0, x1, y1, conf) in pixels of that image."""
    import io
    buf = io.BytesIO()
    image.save(buf, format="PNG")
    env = dict(os.environ, OMP_THREAD_LIMIT=os.environ.get("OMP_THREAD_LIMIT", "2"))
    r = subprocess.run(["tesseract", "stdin", "stdout", "-l", lang, "--psm", str(psm), "tsv"],
                       input=buf.getvalue(), capture_output=True, env=env)
    if r.returncode:
        raise RuntimeError("tesseract: " + r.stderr.decode(errors="replace").strip()[:300])
    lines = {}
    for row in r.stdout.decode("utf-8", errors="replace").splitlines()[1:]:
        f = row.split("\t")
        if len(f) < 12 or f[0] != "5" or not f[11].strip():
            continue
        left, top, width, height = (int(v) for v in f[6:10])
        key = tuple(int(v) for v in f[1:5])
        lines.setdefault(key, []).append((f[11].strip(), left, top, left + width, top + height,
                                          float(f[10])))
    return [lines[k] for k in sorted(lines)]


def _letters(text):
    return sum(c.isalpha() for c in text)


class Page:
    def __init__(self, png, ink_mask=False):
        import numpy as np
        from PIL import Image
        self.np = np
        stem = os.path.splitext(png)[0]
        with open(stem + ".layout.json", encoding="utf-8") as f:
            self.layout = json.load(f)
        with Image.open(png) as im:
            self.grey = np.asarray(im.convert("L"))
        self.h, self.w = self.grey.shape
        self.paper = int(np.percentile(self.grey, 90))
        self.masked = False
        if ink_mask and os.path.exists(stem + ".ink.png"):
            with Image.open(stem + ".ink.png") as mask:
                ink = np.asarray(mask.convert("L")) > 127
            if ink.shape == self.grey.shape:
                # a little wider than the mask: the grey rim of a stroke is ink too
                grown = ink.copy()
                for dy, dx in ((0, 1), (0, -1), (1, 0), (-1, 0), (0, 2), (0, -2), (2, 0), (-2, 0)):
                    grown |= np.roll(ink, (dy, dx), axis=(0, 1))
                self.grey = np.where(grown, self.paper, self.grey).astype(np.uint8)
                self.masked = True

    def strip(self, top_line, x0, x1, above, below):
        """The strip from `above` px above to `below` px below a staff line (negative
        `above` starts below it), straightened along that line, with stretched
        contrast. Returns (PIL image scaled by SCALE, function image xy -> page xy)."""
        from PIL import Image
        np = self.np
        x0, x1 = max(0, int(x0)), min(self.w, int(x1))
        xs = np.arange(x0, x1)
        ys = _line_y(top_line, xs)
        height = int(above + below)
        if height < 8 or len(xs) < 8:
            return None, None
        rows = (np.round(ys)[None, :] - above + np.arange(height)[:, None]).astype(int)
        ok = (rows >= 0) & (rows < self.h)
        band = np.where(ok, self.grey[np.clip(rows, 0, self.h - 1), xs[None, :]], self.paper)
        lo, hi = np.percentile(band, (1, 99))
        band = np.clip((band.astype(float) - lo) * 255.0 / max(1.0, hi - lo), 0, 255).astype(np.uint8)
        img = Image.fromarray(band)
        img = img.resize((round(img.width * SCALE), round(img.height * SCALE)), Image.LANCZOS)

        def to_page(x, y):
            px = min(len(xs) - 1, max(0, round(x / SCALE)))
            return int(x0 + px), int(round(ys[px] - above + y / SCALE))
        return img, to_page


def _read_strip(page, line, x0, x1, above, below, lang):
    img, to_page = page.strip(line, x0, x1, above, below)
    out = []
    if img is None:
        return out
    ink = page.np.asarray(img) < 128
    for words in _ocr(img, lang):
        ws = []
        for text, wx0, wy0, wx1, wy1, conf in words:
            px0, py0 = to_page(wx0, wy0)
            px1, py1 = to_page(wx1, wy1)
            # the blank gaps inside the word, in page pixels: [x of the middle, width]
            cols = ink[max(0, wy0):wy1, max(0, wx0):wx1].any(axis=0)
            gaps, run = [], 0
            for i, filled in enumerate(cols):
                if not filled:
                    run += 1
                    continue
                if run and i > run:
                    gaps.append([to_page(wx0 + i - run / 2, wy0)[0], round(run / SCALE, 1)])
                run = 0
            ws.append({"text": text, "x0": px0, "x1": px1, "y0": py0, "y1": py1, "conf": round(conf),
                       "gaps": gaps, "height": round((wy1 - wy0) / SCALE)})
        if ws:
            out.append(ws)
    return out


def _lyric_lines(lines):
    """Keep the lines that look like sung text and give them verse numbers: the
    printed number where one starts the line, else the place among the lines."""
    kept = []
    for ws in lines:
        texts = [w["text"] for w in ws]
        if sum(_letters(t) >= 2 for t in texts) < MIN_WORDS or sum(map(_letters, texts)) < MIN_LETTERS:
            continue
        good = [w["conf"] for w in ws if _letters(w["text"]) >= 2]
        if sum(good) / len(good) < MIN_CONF:
            continue
        number = None
        m = re.fullmatch(r"(\d)[.,:]?", ws[0]["text"])
        if m:
            number, ws = int(m[1]), ws[1:]
        else:
            m = re.match(r"(\d)[.,]\s*(?=\w)", ws[0]["text"])
            if m:
                number = int(m[1])
                ws = [dict(ws[0], text=ws[0]["text"][m.end():])] + ws[1:]
        kept.append({"number": number, "words": ws,
                     "y": round(sum((w["y0"] + w["y1"]) / 2 for w in ws) / len(ws)),
                     "conf": round(sum(good) / len(good))})
    kept.sort(key=lambda l: l["y"])
    # printed numbers are trusted where they rise through the lines; else count
    numbers = [l["number"] for l in kept]
    rising = all(n is not None for n in numbers) and numbers == sorted(set(numbers))
    for i, l in enumerate(kept):
        l["verse"] = l["number"] if rising else i + 1
        l["numbered"] = l.pop("number") is not None and rising
    return kept


def read_page(png, lang="deu", ink_mask=False):
    page = Page(png, ink_mask)
    systems = page.layout["systems"]
    bands, labels = [], []
    for si, system in enumerate(systems):
        staffs = system["staffs"]
        for ti, staff in enumerate(staffs):
            space = staff["space"]
            bottom = staff["lines"][4]
            xs = [p[0] for p in bottom]
            x0, x1 = min(xs) - 7 * space, max(xs) + 2 * space
            mid = (min(xs) + max(xs)) / 2
            y_here = float(_line_y(bottom, [mid])[0])
            if ti + 1 < len(staffs):
                nxt = staffs[ti + 1]["lines"][0]
            elif si + 1 < len(systems):
                nxt = systems[si + 1]["staffs"][0]["lines"][0]
            else:
                nxt = None
            room = float(_line_y(nxt, [mid])[0]) - y_here if nxt else 14 * space
            if ti + 1 == len(staffs) and nxt is not None:
                room = min(room, 16 * space)        # below a system: not into the next title
            below = room - 0.4 * space
            above = -0.4 * space
            if below + above < 2.5 * space:
                continue
            lines = _lyric_lines(_read_strip(page, bottom, x0, x1, above, below, lang))
            if lines:
                ys = [w[k] for l in lines for w in l["words"] for k in ("y0", "y1")]
                bands.append({"system": si, "staff": ti,
                              "box": [round(max(0, x0)), min(ys), round(min(page.w, x1)), max(ys)],
                              "lines": [{"verse": l["verse"], "numbered": l["numbered"], "y": l["y"],
                                         "conf": l["conf"],
                                         "words": [{k: w[k] for k in ("text", "x0", "x1", "conf",
                                                                             "gaps", "height")}
                                                   for w in l["words"]]} for l in lines]})
        # part names stand left of the first staffs
        if si == 0:
            for ti, staff in enumerate(staffs):
                space = staff["space"]
                left = min(p[0] for p in staff["lines"][0])
                if left < 5 * space:
                    continue
                found = _read_strip(page, staff["lines"][0], 0, left - 0.8 * space,
                                    2.5 * space, 6.5 * space, lang)
                words = [w["text"] for ws in found for w in ws
                         if _letters(w["text"]) >= 3 and w["conf"] >= 60]
                if words:
                    labels.append({"system": 0, "staff": ti, "text": " ".join(words)})
    header = []
    if systems:
        first = systems[0]["staffs"][0]
        top = first["lines"][0]
        space = first["space"]
        y_top = min(p[1] for p in top)
        if y_top > 8 * space:
            for ws in _read_strip(page, top, 0, page.w, y_top - 1, -2.5 * space, lang):
                good = [w for w in ws if _letters(w["text"]) >= 2]
                if not good or sum(w["conf"] for w in good) / len(good) < 30:
                    continue
                header.append({"text": " ".join(w["text"] for w in ws),
                               "x0": min(w["x0"] for w in ws), "x1": max(w["x1"] for w in ws),
                               "y": round(sum((w["y0"] + w["y1"]) / 2 for w in ws) / len(ws)),
                               "height": round(sorted(w["y1"] - w["y0"] for w in ws)[len(ws) // 2]),
                               "conf": round(sum(w["conf"] for w in good) / len(good))})
            header.sort(key=lambda h: h["y"])
    version = subprocess.run(["tesseract", "--version"], capture_output=True, text=True)
    reader = (version.stdout or version.stderr).splitlines()[0].strip() if version.returncode == 0 else "?"
    return {"bands": bands, "header": header, "labels": labels, "lang": lang, "reader": reader,
            "ink_masked": page.masked}


def main(png, lang="deu", ink_mask=False):
    if not LANGS.fullmatch(lang):
        print(f"text: bad language {lang!r}", file=sys.stderr)
        return 2
    try:
        result = read_page(png, lang, ink_mask)
    except (OSError, RuntimeError, KeyError, ValueError) as e:
        print(f"text: {png}: {e}", file=sys.stderr)
        return 1
    out = os.path.splitext(png)[0] + ".text.json"
    with open(out + ".tmp", "w", encoding="utf-8") as f:
        json.dump(result, f, indent=1, sort_keys=True, ensure_ascii=False)
        f.write("\n")
    os.replace(out + ".tmp", out)
    return 0
