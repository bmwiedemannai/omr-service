"""omrpipe command line: one subcommand per pipeline stage or tool.

  omrpipe ingest IN OUT.png                      uploaded image -> upright PNG without metadata
  omrpipe text PAGE.png [--lang deu]             lyrics, title and part names -> PAGE.text.json
  omrpipe assemble --job DIR                     page readings -> out/score.musicxml, out/bars.json
  omrpipe reader --job DIR [--model PATH]        the map reader's word per bar -> out/reader.json
  omrpipe review --job DIR                       out/review.json, out/provenance.json
  omrpipe pack --job DIR                         out/result.zip (byte-stable)
  omrpipe describe FILE.musicxml                 what an engine found (parts, bars, key, ...)
  omrpipe compare TRUTH.ly FILE.musicxml --staves "S,A;T,B"
                                                 compare a reading with a hand-made file;
                                                 --staves names the LilyPond variables per
                                                 staff (top to bottom), upper voice first
  omrpipe work ACTION WORK.json NAME NAME ...    a whole work from a manifest: pages, propose,
                                                 job, prefix, read, run, adapt, bars, truth, lytruth, score, rows (see
                                                 omrpipe/work.py)
  omrpipe lynotes FILE.ly                        the notes of a LilyPond file bar by bar, read
                                                 by LilyPond itself
"""
import argparse
import json
import sys

from . import VERSION, compare


def _dump(obj):
    json.dump(obj, sys.stdout, indent=1, sort_keys=True, ensure_ascii=False)
    sys.stdout.write("\n")


def main(argv=None):
    ap = argparse.ArgumentParser(prog="omrpipe", description=__doc__.split("\n")[0])
    ap.add_argument("--version", action="version", version=VERSION)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("ingest", help="uploaded image -> upright PNG without metadata")
    p.add_argument("src")
    p.add_argument("dst")
    p.add_argument("--max-pixels", type=int, default=None)
    p.add_argument("--turn", help="auto, or degrees counterclockwise (0, 90, 180, 270); "
                                  "default: only what EXIF says")
    p.add_argument("--turn-lang", default="eng", help="Tesseract language(s) for --turn auto")
    p = sub.add_parser("text", help="read the text around the staffs of a page")
    p.add_argument("png")
    p.add_argument("--lang", default="deu")
    p.add_argument("--ink-mask", action="store_true", help="paint out the music ink homr marked")
    for name, text in (("assemble", "build the score from the page readings"),
                       ("review", "write the double-check list and the provenance record"),
                       ("pack", "write the result archive")):
        p = sub.add_parser(name, help=text)
        p.add_argument("--job", required=True, help="the job directory")
    p = sub.add_parser("reader", help="the map reader's word on every bar (see omrpipe/reader.py)")
    p.add_argument("--job", required=True, help="the job directory")
    p.add_argument("--model", help="reader model (default: the job's, else the script's)")
    p.add_argument("--det", help="detector model (default: the job's, else the script's)")
    p.add_argument("--threads", type=int, default=4)
    p.add_argument("--cache", help="directory for the detector's class maps")
    p.add_argument("--key", type=int, help="key signature in fifths (default: the job's, else the reading's)")
    p = sub.add_parser("describe", help="what an engine found in a MusicXML file")
    p.add_argument("file")
    p = sub.add_parser("compare", help="compare a reading with a hand-made LilyPond file")
    p.add_argument("truth")
    p.add_argument("file")
    p.add_argument("--staves", required=True,
                   help='LilyPond variables per staff, e.g. "SVoice,AVoice;TVoice,BVoice"')
    p = sub.add_parser("work", help="a whole work from a manifest (see omrpipe/work.py)")
    p.add_argument("action", choices=("pages", "propose", "job", "prefix", "read", "run", "adapt", "bars",
                                     "truth", "lytruth", "score", "rows"))
    p.add_argument("manifest")
    p.add_argument("names", nargs="+", help="SOURCE MOVEMENT; for truth: MOVEMENT SOURCE SOURCE; "
                                          "for lytruth: MOVEMENT")
    p.add_argument("--truth", help="truth file (default: truth/mNN.json next to the manifest)")
    p.add_argument("--out", help="truth: the file to write")
    p.add_argument("--also", help="truth: a third source that settles a bar the two differ in")
    p.add_argument("--parts", help="only these parts, e.g. S,A,T,B")
    p.add_argument("--no-adapt", action="store_true",
                   help="run: no per-document adaptation of the map reader afterwards")
    p = sub.add_parser("lynotes", help="the notes of a LilyPond file bar by bar")
    p.add_argument("file")
    p = sub.add_parser("risk", help="the risk model of the review list (see omrpipe/risk.py)")
    p.add_argument("action", choices=("fit", "test", "show"))
    p.add_argument("files", nargs="*", help="rows files; for show: a model file")
    p.add_argument("--out", help="fit: the model file to write (default: the one in use)")
    a = ap.parse_args(argv)
    if a.cmd == "ingest":
        from . import ingest
        return ingest.main(a.src, a.dst, a.max_pixels or ingest.MAX_PIXELS, a.turn, a.turn_lang)
    if a.cmd == "text":
        from . import text
        return text.main(a.png, a.lang, a.ink_mask)
    if a.cmd == "assemble":
        from . import assemble
        return assemble.main(a.job)
    if a.cmd in ("review", "pack"):
        from . import review
        return getattr(review, a.cmd)(a.job)
    if a.cmd == "reader":
        from . import reader
        return reader.main(a.job, a.model, a.threads, a.cache, a.key, a.det)
    if a.cmd == "work":
        from . import work
        return work.main(a)
    if a.cmd == "lynotes":
        from . import lynotes
        return lynotes.main(a.file)
    if a.cmd == "risk":
        from . import risk
        return risk.main(a)
    if a.cmd == "describe":
        _dump(compare.describe(a.file))
    elif a.cmd == "compare":
        staves = [s.split(",") for s in a.staves.split(";")]
        _dump(compare.compare(a.truth, staves, a.file))
    return 0


if __name__ == "__main__":
    sys.exit(main())
