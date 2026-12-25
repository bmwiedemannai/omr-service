"""omrpipe command line: one subcommand per pipeline stage or tool.

  omrpipe ingest IN OUT.png                      uploaded image -> upright PNG without metadata
  omrpipe text PAGE.png [--lang deu]             lyrics, title and part names -> PAGE.text.json
  omrpipe assemble --job DIR                     page readings -> out/score.musicxml, out/bars.json
  omrpipe carry --job DIR                        clef and key carried across systems and pages
                                                 -> out/carry.json, page/NAME.carry.json
  omrpipe reader --job DIR [--model PATH]        the map reader's word per bar -> out/reader.json
  omrpipe ink --job DIR [--det PATH]             the pixel ledger's signs per bar -> out/ink.json
  omrpipe variants plan|compare --job DIR      the variant stage (on by default) -> var/, out/variants.json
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
  omrpipe editions WORK.json A B MOVEMENT ... --out DIR
                                                 one reading taken bar by bar from two
                                                 editions, with provenance and review items
  omrpipe scans NAME=PDF|imslp:FILE ... --out DIR   the scans of a work ranked from a seeded
                                                 sample of pages (marked share, homr = reader)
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
    p = sub.add_parser("carry", help="clef and key carried across systems and pages (see omrpipe/carry.py)")
    p.add_argument("--job", required=True, help="the job directory")
    p = sub.add_parser("reader", help="the map reader's word on every bar (see omrpipe/reader.py)")
    p.add_argument("--job", required=True, help="the job directory")
    p.add_argument("--model", help="reader model (default: the job's, else the script's)")
    p.add_argument("--det", help="detector model (default: the job's, else the script's)")
    p.add_argument("--threads", type=int, default=4)
    p.add_argument("--cache", help="directory for the detector's class maps")
    p.add_argument("--key", type=int, help="key signature in fifths (default: the job's, else the reading's)")
    p = sub.add_parser("ink", help="the pixel ledger's signs on every bar (see omrpipe/ledger_ink.py)")
    p.add_argument("--job", required=True, help="the job directory")
    p.add_argument("--det", help="detector model (default: the job's, else the script's)")
    p.add_argument("--threads", type=int, default=4)
    p.add_argument("--cache", help="directory for the detector's class and confidence maps")
    p = sub.add_parser("variants", help="doubtful systems read again from transformed images (see omrpipe/variants.py)")
    p.add_argument("action", choices=("plan", "compare"))
    p.add_argument("--job", required=True, help="the job directory")
    p.add_argument("--pre", type=float, default=None, help="plan: bars from this risk on (default variants.PRE)")
    p.add_argument("--min-marked", type=int, default=0,
                   help="plan: only pages where the first review marks this many bars or more")
    p = sub.add_parser("describe", help="what an engine found in a MusicXML file")
    p.add_argument("file")
    p = sub.add_parser("compare", help="compare a reading with a hand-made LilyPond file")
    p.add_argument("truth")
    p.add_argument("file")
    p.add_argument("--staves", required=True,
                   help='LilyPond variables per staff, e.g. "SVoice,AVoice;TVoice,BVoice"')
    p = sub.add_parser("work", help="a whole work from a manifest (see omrpipe/work.py)")
    p.add_argument("action", choices=("pages", "propose", "job", "prefix", "read", "run", "adapt", "bars",
                                     "truth", "lytruth", "truthcheck", "score", "rows", "ledger"))
    p.add_argument("manifest")
    p.add_argument("names", nargs="+", help="SOURCE MOVEMENT; for truth: MOVEMENT SOURCE SOURCE; "
                                          "for lytruth: MOVEMENT; for truthcheck: all or MOVEMENT ...")
    p.add_argument("--truth", help="truth file (default: truth/mNN.json next to the manifest); "
                                   "truthcheck: a directory of truth files")
    p.add_argument("--out", help="truth: the file to write")
    p.add_argument("--also", help="truth: a third source that settles a bar the two differ in")
    p.add_argument("--parts", help="only these parts, e.g. S,A,T,B")
    p.add_argument("--no-adapt", action="store_true",
                   help="run: no per-document adaptation of the map reader afterwards")
    p.add_argument("--homr", default="homr-n9a",
                   help="read: the farm's homr engine (default homr-n9a: N2 staff fixes + N9 round-A transformer; homr-svc = shipped transformer)")
    p.add_argument("--survey", action="append", default=[],
                   help="ledger: an e11c_survey.py output for the source's pages (repeatable)")
    p = sub.add_parser("draft", help="a work manifest drafted from the map reader's survey (see omrpipe/draft.py)")
    p.add_argument("--survey", required=True)
    p.add_argument("--source", required=True)
    p.add_argument("--file", required=True, help="the source's PDF")
    p.add_argument("--dpi", type=int)
    p.add_argument("--first", type=int, default=1, help="PDF page of the survey's first image")
    p.add_argument("--name", help="the work's name")
    p.add_argument("--ocr", action="store_true", help="part names and headings by Tesseract")
    p.add_argument("--out", required=True)
    p = sub.add_parser("confirm", help="show a drafted manifest, unsure fields first; change and accept it")
    p.add_argument("draft")
    p.add_argument("--set", action="append", help="FIELD=VALUE, e.g. movements.2.key=-1")
    p.add_argument("--accept", action="store_true")
    p.add_argument("--write")
    p = sub.add_parser("lynotes", help="the notes of a LilyPond file bar by bar")
    p.add_argument("file")
    p = sub.add_parser("editions", help="one reading taken bar by bar from two editions (see omrpipe/editions.py)")
    p.add_argument("manifest")
    p.add_argument("a", help="the source read better as a whole")
    p.add_argument("b", help="the second source")
    p.add_argument("movements", nargs="+")
    p.add_argument("--out", required=True)
    p.add_argument("--map", help="JSON {movement: [[a_bar|null, b_bar|null], ...]} instead of the alignment")
    p.add_argument("--agree-clears", action="store_true",
                   help="two doubtful readings with the same notes are not marked")
    p.add_argument("--no-musicxml", action="store_true")
    p.add_argument("--checks", help="the checks a reading must pass, of risk,reader,fill,reader_fill,ink "
                                    "(default editions.CHECKS)")
    p = sub.add_parser("scans", help="choose the better scan of a work from a sample of pages (see omrpipe/scans.py)")
    p.add_argument("scans", nargs="*", help="NAME=PDF or NAME=imslp:FILE")
    p.add_argument("--out", help="the directory for the samples and ranking.json")
    p.add_argument("--pages", type=int, default=12, help="sample pages per scan")
    p.add_argument("--seed", type=int, default=1)
    p.add_argument("--range", action="append", help="NAME=FIRST-LAST: the PDF pages to sample from")
    p.add_argument("--dpi", type=int, default=300)
    p.add_argument("--config", help="the service configuration with the engines (default as `work run`)")
    p.add_argument("--rank", help="only rank again what this directory holds")
    p.add_argument("--checker", action="store_true", help="also run the checker on the sample (slow)")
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
    if a.cmd == "variants":
        from . import variants
        return variants.main(a.action, a.job, variants.PRE if a.pre is None else a.pre, a.min_marked)
    if a.cmd == "ink":
        from . import ledger_ink
        return ledger_ink.main(a.job, a.threads, a.cache, a.det)
    if a.cmd == "carry":
        from . import carry
        return carry.main(a.job)
    if a.cmd == "reader":
        from . import reader
        return reader.main(a.job, a.model, a.threads, a.cache, a.key, a.det)
    if a.cmd == "work":
        from . import work
        return work.main(a)
    if a.cmd in ("draft", "confirm"):
        from . import draft
        return draft.main(a)
    if a.cmd == "lynotes":
        from . import lynotes
        return lynotes.main(a.file)
    if a.cmd == "scans":
        from . import scans
        if not a.rank and not (a.scans and a.out):
            ap.error("scans: NAME=SOURCE ... and --out, or --rank DIR")
        return scans.main(a)
    if a.cmd == "editions":
        from . import editions
        return editions.main(a)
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
