"""lynotes: the notes of a LilyPond file bar by bar, as LilyPond itself understands it.

usage: omrpipe lynotes FILE.ly                 prints {"staves": [...], "bars": n} as JSON

`lytruth` reads simple hand-made files with its own small parser. This module asks
LilyPond: the file is compiled (no pages are written) with a listener in every
Voice, so everything LilyPond can read is covered: \\absolute and \\relative,
chords, tuplets, \\partial, \\repeat volta with alternatives, variables in variables,
temporary voices. Repeats are not unfolded: the bars are those of the print.

Result per staff (top to bottom as LilyPond creates them, lyrics are no staff):
  {"id": "upper", "voices": ["soprano", "alto"],
   "bars": [["0:65/1", "0:62/1", "1:65/1", ...], ...]}      musicxml.fmt tokens
A bar is the set of its noteheads (onset in the bar in quarters : MIDI pitch /
duration in quarters), each once: a notehead two voices share, same onset, pitch and
duration, is one notehead in the print. A note tied to the one before it counts like
any other (as `omrpipe work bars` counts them). Grace notes are left out. A pickup is
a bar of its own, and its onsets count from the first thing in it (note, rest or
skip of any voice), the way a reader of the page sees it.
"""
import json
import os
import subprocess
import sys
import tempfile
from fractions import Fraction

from . import musicxml

LISTENER = r"""
#(define omrpipe-port (open-file (getenv "OMRPIPE_NOTES") "a"))
#(define omrpipe-staffs '())
#(define (omrpipe-staff-number context)
   (let ((staff (ly:context-find context 'Staff)))
     (if (not staff) -1
         (begin
           (if (not (assq staff omrpipe-staffs))
               (set! omrpipe-staffs
                     (acons staff (length omrpipe-staffs) omrpipe-staffs)))
           (cdr (assq staff omrpipe-staffs))))))
#(define (omrpipe-line context kind pitch duration)
   (let* ((now (ly:context-current-moment context))
          (pos (ly:context-property context 'measurePosition))
          (staff (ly:context-find context 'Staff)))
     (format omrpipe-port "~a\t~a\t~a\t~a\t~a\t~a\t~a\t~a\t~a\n"
             kind (omrpipe-staff-number context)
             (if staff (ly:context-id staff) "") (ly:context-id context)
             (ly:moment-main now) (ly:moment-grace now) (ly:moment-main pos)
             (if pitch (+ 60 (ly:pitch-semitones pitch)) "-")
             (if duration (ly:moment-main (ly:duration-length duration)) "-"))))
#(define (omrpipe-staff-engraver context)
   (make-engraver
    ((initialize engraver) (omrpipe-staff-number context))))
#(define (omrpipe-voice-engraver context)
   (make-engraver
    (listeners
     ((note-event engraver event)
      (omrpipe-line context "note" (ly:event-property event 'pitch)
                    (ly:event-property event 'duration)))
     ((rest-event engraver event)
      (omrpipe-line context "rest" #f (ly:event-property event 'duration)))
     ((multi-measure-rest-event engraver event)
      (omrpipe-line context "rest" #f (ly:event-property event 'duration)))
     ((skip-event engraver event)
      (omrpipe-line context "skip" #f (ly:event-property event 'duration)))
     ((tie-event engraver event)
      (omrpipe-line context "tie" #f #f)))
    ((finalize engraver) (force-output omrpipe-port))))
\layout {
  \context { \Staff \consists #omrpipe-staff-engraver }
  \context { \Voice \consists #omrpipe-voice-engraver }
}
"""


def events(path, timeout=300):
    """The raw lines of the listener: [(kind, staff number, staff id, voice id, moment,
    grace, position in the measure, midi | None, duration | None)], times in whole notes."""
    with tempfile.TemporaryDirectory() as tmp:
        settings, notes = os.path.join(tmp, "listener.ily"), os.path.join(tmp, "notes.tsv")
        with open(settings, "w", encoding="utf-8") as f:
            f.write(LISTENER)
        env = dict(os.environ, OMRPIPE_NOTES=notes, LC_ALL="C.UTF-8")
        src = os.path.abspath(path)
        r = subprocess.run(["lilypond", "-dno-print-pages", "-dno-point-and-click", "-dbackend=null",
                            f"-dinclude-settings={settings}", "-o", os.path.join(tmp, "out"), src],
                           cwd=os.path.dirname(src), capture_output=True, env=env, timeout=timeout)
        if r.returncode or not os.path.exists(notes):
            raise ValueError(f"lilypond could not read {path}: "
                             + r.stderr.decode(errors="replace").strip()[-400:])
        out = []
        with open(notes, encoding="utf-8") as f:
            for line in f:
                k, staff, sid, vid, now, grace, pos, midi, dur = line.rstrip("\n").split("\t")
                out.append((k, int(staff), sid, vid, Fraction(now), Fraction(grace), Fraction(pos),
                            None if midi == "-" else int(midi), None if dur == "-" else Fraction(dur)))
    return out


def staves(path):
    """See the module text. Raises ValueError where LilyPond cannot read the file."""
    evs = [e for e in events(path) if e[1] >= 0]
    # a bar is known by the moment of its barline: the one before it, or for a pickup
    # (negative position in the measure) the one after it
    def bar_key(e):
        _k, _s, _sid, _v, now, _g, pos, _m, _d = e
        return (now - pos, 0 if pos < 0 else 1)
    timed = [e for e in evs if e[0] != "tie" and not e[5]]
    keys = sorted({bar_key(e) for e in timed})
    index = {k: i for i, k in enumerate(keys)}
    start = {}                            # bar -> the moment of the first thing in it
    for e in timed:
        i = index[bar_key(e)]
        start[i] = min(start.get(i, e[4]), e[4])
    result = {}
    for e in timed:
        entry = result.setdefault(e[1], {"id": e[2], "voices": [], "bars": [set() for _ in keys]})
        if e[3] not in entry["voices"]:
            entry["voices"].append(e[3])
        if e[0] == "note":
            i = index[bar_key(e)]
            entry["bars"][i].add(musicxml.fmt(4 * (e[4] - start[i]), e[7], 4 * e[8]))
    return {"bars": len(keys),
            "staves": [dict(result[s], bars=[sorted(b) for b in result[s]["bars"]])
                       for s in sorted(result)]}


def main(path):
    try:
        json.dump(staves(path), sys.stdout, indent=1, sort_keys=True)
    except ValueError as e:
        print(f"lynotes: {e}", file=sys.stderr)
        return 2
    sys.stdout.write("\n")
    return 0
