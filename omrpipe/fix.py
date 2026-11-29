"""A bar written out by hand replaces what was read.

The notation is the one of the older project's piano_apply.py:

    F3/1 A3/1 C4/1 | F3/1 F3/1 F3/1

voices are separated by `|` (upper voice first); every event is PITCH/DURATION with
the duration in quarters (1/2 = an eighth, 3/2 = a dotted quarter); the pitches of a
chord are joined by `+` (C4+E4/1); `r` is a rest, `s` a silent gap; `~` after the
duration ties the note to the next. Pitches are written C4, F#3, Bb2, Eb5.
"""
import re
import xml.etree.ElementTree as ET
from fractions import Fraction

PITCH = re.compile(r"([A-Ga-g])([#b]{0,2})(-?\d)")
TYPES = [(Fraction(8), "breve"), (Fraction(4), "whole"), (Fraction(2), "half"), (Fraction(1), "quarter"),
         (Fraction(1, 2), "eighth"), (Fraction(1, 4), "16th"), (Fraction(1, 8), "32nd"),
         (Fraction(1, 16), "64th")]


def parse(text):
    """-> [[(pitches or None for a rest or "gap", duration in quarters, tied)]] per voice.
    Raises ValueError with a message for the user."""
    voices = []
    for chunk in text.split("|"):
        events = []
        for token in chunk.split():
            m = re.fullmatch(r"(\S+?)/(\d+(?:/\d+)?)(~?)", token)
            if not m:
                raise ValueError(f"'{token}' is not PITCH/DURATION, e.g. F#4/1 or r/1/2")
            try:
                dur = Fraction(m[2])
            except ZeroDivisionError:
                raise ValueError(f"'{token}': a duration cannot be divided by nothing") from None
            if dur <= 0:
                raise ValueError(f"'{token}': the duration must be more than nothing")
            if m[1] in ("r", "s"):
                events.append((None if m[1] == "r" else "gap", dur, False))
                continue
            pitches = []
            for name in m[1].split("+"):
                p = PITCH.fullmatch(name)
                if not p:
                    raise ValueError(f"'{name}' is not a pitch like C4, F#3 or Bb2")
                alter = p[2].count("#") - p[2].count("b")
                pitches.append((p[1].upper(), alter, int(p[3])))
            events.append((pitches, dur, bool(m[3])))
        if events:
            voices.append(events)
    if not voices:
        raise ValueError("no notes in the correction")
    return voices


def _type(quarters):
    for base, name in TYPES:
        for dots, factor in ((0, 1), (1, Fraction(3, 2)), (2, Fraction(7, 4))):
            if base * factor == quarters:
                return name, dots
    return None, 0


def notes(voices, div, place):
    """The parsed voices as MusicXML <note> elements with their times:
    [(time in divisions, element, voice number as text, duration in divisions,
    is a chord member)]. place(time in quarters) gives the pixel position to write
    into the note, or None. Raises ValueError if a duration does not fit `div`."""
    out = []
    for vi, events in enumerate(voices):
        t = Fraction(0)
        for pitches, dur, tied in events:
            ticks = dur * div
            if ticks.denominator != 1:
                raise ValueError(f"a duration of {dur} quarters cannot be written in this score")
            if pitches == "gap":
                t += dur
                continue
            for k, pitch in enumerate(pitches or [None]):
                el = ET.Element("note")
                if k:
                    ET.SubElement(el, "chord")
                if pitch is None:
                    ET.SubElement(el, "rest")
                else:
                    p = ET.SubElement(el, "pitch")
                    ET.SubElement(p, "step").text = pitch[0]
                    if pitch[1]:
                        ET.SubElement(p, "alter").text = str(pitch[1])
                    ET.SubElement(p, "octave").text = str(pitch[2])
                ET.SubElement(el, "duration").text = str(ticks.numerator)
                if tied and pitch is not None:
                    ET.SubElement(el, "tie", {"type": "start"})
                ET.SubElement(el, "voice").text = str(vi + 1)
                name, dots = _type(dur)
                if name:
                    ET.SubElement(el, "type").text = name
                    for _ in range(dots):
                        ET.SubElement(el, "dot")
                if len(voices) > 1 and pitch is not None:
                    ET.SubElement(el, "stem").text = "up" if vi == 0 else "down"
                if tied and pitch is not None:
                    ET.SubElement(ET.SubElement(el, "notations"), "tied", {"type": "start"})
                pos = place(t) if pitch is not None else None
                if pos:
                    el.append(ET.Comment(f" imgpos: {pos[0]}, {pos[1]} "))
                out.append(((t * div).numerator, el, str(vi + 1), ticks.numerator, k > 0))
            t += dur
    return out
