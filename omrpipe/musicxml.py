"""Read the notes and attributes of a MusicXML file (stdlib only).

Works on the files homr, Audiveris and gamera-omr write, including elements out of
schema order (homr puts <alter> after <octave>) and homr's position comments
(`<!-- imgpos: x, y -->`) or sheetscan's position ids (`n12-p0-340-512`).
"""
import re
import xml.etree.ElementTree as ET
import zipfile
from fractions import Fraction
from typing import NamedTuple

STEP = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
NAMES = "C C# D Eb E F F# G Ab A Bb B".split()


class Note(NamedTuple):
    part: int               # index of the <part>
    staff: int              # 1-based staff inside the part
    voice: str              # the engine's voice id
    bar: int                # 0-based index of the <measure> in its part
    onset: Fraction         # quarters from the start of the bar
    midi: int | None        # None = rest
    dur: Fraction           # quarters; 0 for grace notes
    tie_stop: bool = False  # continues a note tied from before
    tie_start: bool = False
    chord: bool = False     # shares stem and onset with the note before
    grace: bool = False
    whole_bar: bool = False  # a rest that stands for the whole bar
    pos: tuple[int, int] | None = None   # pixel position on the input image
    page: int | None = None              # page index, where the engine gives one
    check: dict | None = None            # the reader's own doubts: homr's `check:` comment


class Attr(NamedTuple):
    part: int
    bar: int
    kind: str               # "clef", "key", "time", "barline"
    staff: int              # 1-based; 0 = all staves of the part
    value: str              # "G2", "F4", "G2-8"; fifths "-2"; "3/4"; "light-heavy"
    sure: float | None = None   # the reader's probability for it, where it wrote one
    check: dict | None = None   # a clef's `check:` comment: {"octave": "-1", "seen": "1/2", "near": "0"}
    left: bool = False          # a barline at the start of its bar (a repeat that opens there)


def _sure(el):
    """The probability in a reader's `<!-- check: pr=0.62 -->` comment directly in `el`."""
    for child in el:
        if not isinstance(child.tag, str):
            m = re.search(r"check:.*\bpr=([0-9.]+)", child.text or "")
            if m:
                return float(m[1])
    return None


class Score(NamedTuple):
    notes: list[Note]
    attrs: list[Attr]
    bars: list[int]          # number of measures per part
    staves: list[int]        # number of staves per part
    systems: list[list[int]]  # per part: bar indices that start a new system
    names: list[str]         # part names


def load(path):
    """Parse a .musicxml / .xml / .mxl file into an ElementTree root, keeping comments."""
    if str(path).endswith(".mxl"):
        with zipfile.ZipFile(path) as z:
            name = sorted(n for n in z.namelist()
                          if n.endswith(".xml") and not n.startswith("META-INF"))[0]
            data = z.read(name)
    else:
        with open(path, "rb") as f:
            data = f.read()
    # Audiveris writes <divisions>0</divisions> for systems of whole-bar rests only
    data = data.replace(b"<divisions>0</divisions>", b"<divisions>1</divisions>")
    parser = ET.XMLParser(target=ET.TreeBuilder(insert_comments=True))
    return ET.fromstring(data, parser=parser)


def _position(note):
    """(x, y, page) from homr's comment or a sheetscan id; None if the note has none."""
    for child in note:
        if child.tag is ET.Comment:
            m = re.search(r"imgpos:\s*(-?\d+),\s*(-?\d+)", child.text or "")
            if m:
                return (int(m[1]), int(m[2])), None
    m = re.search(r"-p(\d+)-(\d+)-(\d+)$", note.get("id", ""))
    if m:
        return (int(m[2]), int(m[3])), int(m[1])
    return None, None


def self_check(note):
    """The reader's own signs of doubt for a note, from homr's `check:` comment:
    {"head": "shared", "off": "2", "pp": "0.507", "pr": "0.998"}; empty if none.
    head is own, unison (two voices on one pitch of the staff, one printed head: no sign
    of doubt), shared or none."""
    for child in note:
        if child.tag is ET.Comment and (child.text or "").strip().startswith("check:"):
            return dict(kv.split("=", 1) for kv in child.text.split()[1:] if "=" in kv)
    return {}


def _clef(clef):
    value = (clef.findtext("sign") or "?") + (clef.findtext("line") or "")
    shift = clef.findtext("clef-octave-change")
    if shift and int(shift):
        value += f"{int(shift) * 8:+d}"       # "G2-8" = treble clef sounding an octave lower
    return value


def read(path):
    """All notes and attributes of the file, in document order."""
    root = load(path)
    notes, attrs, bars, staves, systems, names = [], [], [], [], [], []
    declared = {p.get("id"): (p.findtext("part-name") or "") for p in root.iter("score-part")}
    for pi, part in enumerate(root.findall("part")):
        names.append(declared.get(part.get("id"), ""))
        div = 1
        nstaves = 1
        new_sys = []
        measures = part.findall("measure")
        for bi, meas in enumerate(measures):
            t = Fraction(0)
            last = Fraction(0)           # duration of the last non-chord note
            for el in meas:
                if el.tag == "print":
                    if el.get("new-system") == "yes" or el.get("new-page") == "yes":
                        new_sys.append(bi)
                elif el.tag == "attributes":
                    d = el.findtext("divisions")
                    if d:
                        div = int(d)
                    s = el.findtext("staves")
                    if s:
                        nstaves = max(nstaves, int(s))
                    for c in el.findall("clef"):
                        attrs.append(Attr(pi, bi, "clef", int(c.get("number", "1")), _clef(c),
                                          None, self_check(c) or None))
                    for k in el.findall("key"):
                        attrs.append(Attr(pi, bi, "key", int(k.get("number", "0")),
                                          k.findtext("fifths") or "0"))
                    for tm in el.findall("time"):
                        attrs.append(Attr(pi, bi, "time", int(tm.get("number", "0")),
                                          f"{tm.findtext('beats')}/{tm.findtext('beat-type')}"))
                elif el.tag == "barline":
                    style = el.findtext("bar-style")
                    rep = el.find("repeat")
                    if rep is not None:
                        style = f"repeat-{rep.get('direction')}"
                    if style and style != "regular":
                        attrs.append(Attr(pi, bi, "barline", 0, style, _sure(el), None,
                                          el.get("location") == "left"))
                elif el.tag == "backup":
                    t -= Fraction(int(el.findtext("duration")), div)
                elif el.tag == "forward":
                    t += Fraction(int(el.findtext("duration")), div)
                elif el.tag == "note":
                    grace = el.find("grace") is not None
                    chord = el.find("chord") is not None
                    d = el.findtext("duration")
                    dur = Fraction(int(d), div) if d and not grace else Fraction(0)
                    onset = t - last if chord else t
                    staff = int(el.findtext("staff") or 1)
                    nstaves = max(nstaves, staff)
                    midi = None
                    pitch = el.find("pitch")
                    if pitch is not None:
                        midi = (12 * (int(pitch.findtext("octave")) + 1)
                                + STEP[pitch.findtext("step")]
                                + int(float(pitch.findtext("alter") or 0)))
                    rest = el.find("rest")
                    ties = {x.get("type") for x in el.findall("tie")}
                    pos, page = _position(el)
                    notes.append(Note(
                        pi, staff, el.findtext("voice") or "1", bi, onset, midi, dur,
                        "stop" in ties, "start" in ties, chord, grace,
                        rest is not None and rest.get("measure") == "yes", pos, page,
                        self_check(el) or None))
                    if not chord and not grace:
                        last = dur
                        t += dur
        bars.append(len(measures))
        staves.append(nstaves)
        systems.append(sorted(set(new_sys) | ({0} if measures else set())))
    return Score(notes, attrs, bars, staves, systems, names)


def read_lyrics(path):
    """{verse number: [(part, bar, onset, text, syllabic)]} in document order."""
    root = load(path)
    out = {}
    for pi, part in enumerate(root.findall("part")):
        div = 1
        for bi, meas in enumerate(part.findall("measure")):
            t = last = Fraction(0)
            for el in meas:
                if el.tag == "attributes" and el.findtext("divisions"):
                    div = int(el.findtext("divisions"))
                elif el.tag == "backup":
                    t -= Fraction(int(el.findtext("duration")), div)
                elif el.tag == "forward":
                    t += Fraction(int(el.findtext("duration")), div)
                elif el.tag == "note":
                    chord = el.find("chord") is not None
                    d = el.findtext("duration")
                    dur = Fraction(int(d), div) if d and el.find("grace") is None else Fraction(0)
                    onset = t - last if chord else t
                    for ly in el.findall("lyric"):
                        out.setdefault(int(ly.get("number", "1")), []).append(
                            (pi, bi, onset, ly.findtext("text") or "", ly.findtext("syllabic") or "single"))
                    if not chord and el.find("grace") is None:
                        last = dur
                        t += dur
    return out


def lyric_text(syllables):
    """The syllables of a verse as running text: "Änn-chen von Tha-rau"."""
    return "".join(text + ("-" if kind in ("begin", "middle") else " ")
                   for _p, _b, _o, text, kind in syllables).strip()


def sounding(notes):
    """The notes that start a sound: no rests, no grace notes, no tie continuations."""
    return [n for n in notes if n.midi is not None and not n.grace and not n.tie_stop]


def pitch_name(midi):
    return f"{NAMES[midi % 12]}{midi // 12 - 1}"


FIFTHS = ("F", "C", "G", "D", "A", "E", "B")          # step of a place on the line of fifths, from F = -1


def spell(midi, fifths=0, known=()):
    """The name of a pitch, 'F#4': as the reading spells it in this bar (known: {midi: name}),
    else by the key: from three fifths below the tonic (E flat in C) to eight above (G sharp).
    In A major the black key above G is G#4, not the Ab4 of pitch_name."""
    if midi in known:
        return known[midi]
    pos = next(p for p in range(fifths - 3, fifths + 9) if (7 * p - midi) % 12 == 0)
    step, alter = FIFTHS[(pos + 1) % 7], (pos + 1) // 7
    octave = (midi - alter - STEP[step]) // 12 - 1
    return step + ("#" * alter if alter > 0 else "b" * -alter) + str(octave)


def fmt(onset, midi, dur, name=None):
    """'1.5:Bb4/0.5' = at 1.5 quarters into the bar, B flat 4, half a quarter long.
    name: the pitch as the caller spells it (spell()), else pitch_name's."""
    return f"{float(onset):g}:{'r' if midi is None else name or pitch_name(midi)}/{float(dur):g}"
