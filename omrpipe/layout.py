"""The geometry of a page as the reader found it (homr --write-layout).

A layout file names, in pixels of the page image, the staff lines of every staff, the
barlines, which staffs form a system and which MusicXML file holds which systems. With
it a bar's place on the page is looked up instead of guessed: a note position gives
the system and staff, the barlines give the bar's left and right edge.
"""
import json
import os


class Layout:
    def __init__(self, path):
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        self.dir = os.path.dirname(path)
        self.sections = data["sections"]
        self.systems = data["systems"]
        self.staffs = []                      # (system, staff in system, top, bottom, left, right, space)
        for si, system in enumerate(self.systems):
            for ti, staff in enumerate(system["staffs"]):
                xs = [p[0] for line in staff["lines"] for p in line]
                ys = [p[1] for line in staff["lines"] for p in line]
                self.staffs.append((si, ti, min(ys), max(ys), min(xs), max(xs), staff["space"]))

    def files(self):
        """The MusicXML files of the page in reading order."""
        return [os.path.join(self.dir, s["file"]) for s in self.sections]

    def locate(self, x, y):
        """(system, staff in the system) of a point: the staff whose lines are nearest."""
        best = None
        for si, ti, top, bottom, left, right, space in self.staffs:
            if not left - 4 * space <= x <= right + 4 * space:
                continue
            d = 0 if top <= y <= bottom else min(abs(y - top), abs(y - bottom))
            if best is None or d < best[0]:
                best = (d, si, ti)
        return (best[1], best[2]) if best else None

    def barline_xs(self, system):
        """The x positions where barlines cross the staffs of a system, left to right.
        A barline counts if it lies on the lines of at least one staff; marks between
        or above the staffs (a volta hook, a stem) do not."""
        staffs = [s for s in self.staffs if s[0] == system]
        if not staffs:
            return []
        space = staffs[0][6]
        xs = []
        for x, top, bottom in sorted(self.systems[system]["barlines"]):
            mid = (top + bottom) / 2
            if any(s[2] - space <= mid <= s[3] + space for s in staffs):
                xs.append(x)
        merged = []
        for x in xs:                           # one barline is seen once per staff
            if merged and x - merged[-1][-1] <= 1.5 * space:
                merged[-1].append(x)
            else:
                merged.append([x])
        return [round(sum(g) / len(g)) for g in merged]

    def bar_box(self, system, staff, x0, x1):
        """The box of a bar on the page: from barline to barline around the notes at
        x0..x1 (or the notes' own extent where no barline is found), and three staff
        spaces above and below the staff."""
        s = next((s for s in self.staffs if s[:2] == (system, staff)), None)
        if s is None:
            return None
        _si, _ti, top, bottom, left, right, space = s
        bars = [left] + [x for x in self.barline_xs(system) if left + space < x < right - space] + [right]
        lo = max((b for b in bars if b <= x0), default=left)
        hi = min((b for b in bars if b >= x1), default=right)
        return [round(lo), round(top - 3 * space), round(hi), round(bottom + 3 * space)]

    def bars_in(self, system):
        """Number of bars the barlines of a system show."""
        staffs = [s for s in self.staffs if s[0] == system]
        if not staffs:
            return 0
        left, right, space = min(s[4] for s in staffs), max(s[5] for s in staffs), staffs[0][6]
        inner = [x for x in self.barline_xs(system) if left + 2 * space < x < right - 2 * space]
        return len(inner) + 1
