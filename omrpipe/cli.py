"""omrpipe command line: one subcommand per pipeline stage or tool.

  omrpipe describe FILE.musicxml                 what an engine found (parts, bars, key, ...)
  omrpipe compare TRUTH.ly FILE.musicxml --staves "S,A;T,B"
                                                 compare a reading with a hand-made file;
                                                 --staves names the LilyPond variables per
                                                 staff (top to bottom), upper voice first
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
    p = sub.add_parser("describe", help="what an engine found in a MusicXML file")
    p.add_argument("file")
    p = sub.add_parser("compare", help="compare a reading with a hand-made LilyPond file")
    p.add_argument("truth")
    p.add_argument("file")
    p.add_argument("--staves", required=True,
                   help='LilyPond variables per staff, e.g. "SVoice,AVoice;TVoice,BVoice"')
    a = ap.parse_args(argv)
    if a.cmd == "describe":
        _dump(compare.describe(a.file))
    elif a.cmd == "compare":
        staves = [s.split(",") for s in a.staves.split(";")]
        _dump(compare.compare(a.truth, staves, a.file))
    return 0


if __name__ == "__main__":
    sys.exit(main())
