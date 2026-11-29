"""ingest: turn an uploaded image into the page image every engine reads.

usage: omrpipe ingest IN OUT.png [--max-pixels N]

The type is decided by the file's first bytes, never by its name. The image is
decoded once (with a pixel limit, against decompression bombs), turned upright
according to its EXIF orientation, and written as PNG. Re-encoding drops all metadata
(camera, time, GPS position) and gives every engine the same pixels in the same
orientation. Exit status 2 with a one-line reason if the file is not an image this
stage accepts.
"""
import sys

MAGIC = [(b"\xff\xd8\xff", "jpeg"), (b"\x89PNG\r\n\x1a\n", "png"),
         (b"II*\x00", "tiff"), (b"MM\x00*", "tiff"), (b"%PDF-", "pdf")]
PREVIEW_SIDE = 1600            # the longest side of the preview, in pixels
MAX_PIXELS = 80_000_000        # a 12 MP phone photo has 12 million


def sniff(head):
    """'jpeg', 'png', 'tiff', 'pdf' or None, from the first bytes of a file."""
    for magic, kind in MAGIC:
        if head.startswith(magic):
            return kind
    return None


def ingest(src, dst, max_pixels=MAX_PIXELS):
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


def main(src, dst, max_pixels=MAX_PIXELS):
    try:
        ingest(src, dst, max_pixels)
    except ValueError as e:
        print(f"ingest: {src}: {e}", file=sys.stderr)
        return 2
    return 0
