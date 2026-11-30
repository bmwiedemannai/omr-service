"""ingest: turn an uploaded image into the page image every engine reads.

usage: omrpipe ingest IN OUT.png [--max-pixels N] [--turn auto|0|90|180|270]

The type is decided by the file's first bytes, never by its name. The image is
decoded once (with a pixel limit, against decompression bombs), turned upright
according to its EXIF orientation, and written as PNG. Re-encoding drops all metadata
(camera, time, GPS position) and gives every engine the same pixels in the same
orientation. Exit status 2 with a one-line reason if the file is not an image this
stage accepts.

--turn: a phone held flat over a book does not know which way is up, and its EXIF
orientation says "upright" for a page that lies on its side. A number turns the image
that many degrees counterclockwise; "auto" reads the text of the page in all four
directions and takes the one in which most letters are read (Tesseract; a page of
music has a title, lyrics or at least tempo words). OUT.turn.json records the letters
read in each direction, the turn taken and "sure": false where the best direction has
fewer than MIN_LETTERS letters or less than MARGIN times the second best; such a page
is left as it came. Default: no turn beyond EXIF.
"""
import io
import json
import os
import subprocess
import sys

MAGIC = [(b"\xff\xd8\xff", "jpeg"), (b"\x89PNG\r\n\x1a\n", "png"),
         (b"II*\x00", "tiff"), (b"MM\x00*", "tiff"), (b"%PDF-", "pdf")]
PREVIEW_SIDE = 1600            # the longest side of the preview, in pixels
MAX_PIXELS = 80_000_000        # a 12 MP phone photo has 12 million
TURN_SIDE = 1600               # the page is read for its direction at this size
MIN_LETTERS, MARGIN = 20, 2.0  # --turn auto: what counts as a clear direction
TURN_CONF = 60                 # letters of words Tesseract is at least this sure of


def sniff(head):
    """'jpeg', 'png', 'tiff', 'pdf' or None, from the first bytes of a file."""
    for magic, kind in MAGIC:
        if head.startswith(magic):
            return kind
    return None


def _letters(image, lang):
    """Letters in the words (three letters and more) Tesseract reads with confidence."""
    buf = io.BytesIO()
    image.save(buf, format="PNG")
    env = dict(os.environ, OMP_THREAD_LIMIT=os.environ.get("OMP_THREAD_LIMIT", "1"))
    r = subprocess.run(["tesseract", "stdin", "stdout", "-l", lang, "--psm", "11", "tsv"],
                       input=buf.getvalue(), capture_output=True, env=env)
    if r.returncode:
        raise ValueError("tesseract: " + r.stderr.decode(errors="replace").strip()[:300])
    n = 0
    for row in r.stdout.decode("utf-8", errors="replace").splitlines()[1:]:
        f = row.split("\t")
        word = f[11].strip() if len(f) >= 12 else ""
        if f[0] == "5" and len(word) >= 3 and word.isalpha() and float(f[10]) >= TURN_CONF:
            n += len(word)
    return n


def find_turn(im, lang="eng"):
    """Which way is up: {"letters": {"0": n, "90": n, ...}, "turn": degrees
    counterclockwise, "sure": bool}."""
    small = im.convert("L")
    small.thumbnail((TURN_SIDE, TURN_SIDE))
    letters = {a: _letters(small.rotate(a, expand=True) if a else small, lang)
               for a in (0, 90, 180, 270)}
    order = sorted(letters, key=lambda a: (-letters[a], a))
    best, second = letters[order[0]], letters[order[1]]
    sure = best >= MIN_LETTERS and best >= MARGIN * second
    return {"letters": {str(a): n for a, n in sorted(letters.items())},
            "turn": order[0] if sure else 0, "sure": sure}


def ingest(src, dst, max_pixels=MAX_PIXELS, turn=None, lang="eng"):
    from PIL import Image, ImageOps
    with open(src, "rb") as f:
        kind = sniff(f.read(16))
    if kind not in ("jpeg", "png", "tiff"):
        raise ValueError("not a JPEG, PNG or TIFF image")
    Image.MAX_IMAGE_PIXELS = max_pixels
    try:
        with Image.open(src, formats=[kind.upper()]) as im:
            if im.width * im.height > max_pixels:
                raise ValueError(f"image has more than {max_pixels} pixels")
            im = ImageOps.exif_transpose(im)
            im = im.convert("L" if im.mode in ("1", "L", "I;16", "I") else "RGB")
            if turn is not None:
                found = find_turn(im, lang) if turn == "auto" else {"turn": int(turn), "sure": True}
                if found["turn"]:
                    im = im.rotate(found["turn"], expand=True)
                with open(dst[:-4] + ".turn.json" if dst.endswith(".png") else dst + ".turn.json",
                          "w", encoding="utf-8") as f:
                    json.dump(dict(found, asked=str(turn)), f, indent=1, sort_keys=True)
                    f.write("\n")
            im.info.clear()                 # no colour profile, text chunks or dpi either
            im.save(dst, format="PNG", compress_level=6)
            # a small copy for the web page to draw on
            small = im.copy()
            small.thumbnail((PREVIEW_SIDE, PREVIEW_SIDE))
            small.convert("RGB").save(dst[:-4] + ".preview.jpg" if dst.endswith(".png") else
                                      dst + ".preview.jpg", format="JPEG", quality=70)
    except (OSError, Image.DecompressionBombError, SyntaxError) as e:
        raise ValueError(f"cannot decode the image: {e}") from e
    return kind


def main(src, dst, max_pixels=MAX_PIXELS, turn=None, lang="eng"):
    if turn not in (None, "auto", "0", "90", "180", "270"):
        print(f"ingest: --turn {turn}: auto, 0, 90, 180 or 270", file=sys.stderr)
        return 2
    try:
        ingest(src, dst, max_pixels, turn, lang)
    except ValueError as e:
        print(f"ingest: {src}: {e}", file=sys.stderr)
        return 2
    return 0
