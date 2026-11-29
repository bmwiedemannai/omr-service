"""Put the words read under a staff onto its notes.

A printed lyric line gives words with their place; the notes above it give where the
syllables must sit: one syllable under each note that starts one. Three things the
print leaves open are decided here, and each decision that is a guess is recorded:

  * A word is cut into syllables by its groups of vowels; the last consonant before
    a group opens its syllable. The text thus says how many notes it needs.
  * Words printed so close that the reader ran them together ("diemir") are parted
    with the reader's own word list: a run that is no word but splits into words
    is split.
  * Whether two neighbouring syllables are one word is taken from the print's
    hyphens, else from the word list.
  * Where a line has as many syllables as notes they go one to one; where not, by
    their place on the page, and the line is reported.

Nothing here knows the language beyond the word list and what a vowel is.
"""
import os
import re
import subprocess
import tempfile

VOWELS = set("aeiouyäöüáàâéèêíìîóòôúùû")
_WORDS = {}


def word_list(lang, tessdata=None):
    """The words Tesseract's language data knows, lower case; empty if they cannot
    be had (then nothing is split by words, and that is flagged where it matters)."""
    if lang in _WORDS:
        return _WORDS[lang]
    words = set()
    for one in lang.split("+"):
        data = os.path.join(tessdata or os.environ.get("TESSDATA_PREFIX") or "/usr/share/tessdata",
                            one + ".traineddata")
        if not os.path.exists(data):
            continue
        with tempfile.TemporaryDirectory() as tmp:
            prefix = os.path.join(tmp, one + ".")
            try:
                subprocess.run(["combine_tessdata", "-u", data, prefix], capture_output=True, check=True)
                subprocess.run(["dawg2wordlist", prefix + "lstm-unicharset", prefix + "lstm-word-dawg",
                                prefix + "words"], capture_output=True, check=True)
                with open(prefix + "words", encoding="utf-8", errors="replace") as f:
                    words |= {w.strip().lower() for w in f if len(w.strip()) > 1}
            except (OSError, subprocess.CalledProcessError):
                pass
    _WORDS[lang] = words
    return words


def _core(text):
    return "".join(c for c in text.lower() if c.isalpha())


def fragments(words):
    """Words of a line -> pieces that the print itself separates:
    [{"text", "x0", "x1", "joined": continues the word before (a printed hyphen)}].
    Returns (pieces, open): open = the line ends with a hyphen."""
    out, joined = [], False
    for w in words:
        text = re.sub(r"[’'`´‘](?=[A-ZÄÖÜ])", " ", w["text"])          # a speck read as apostrophe
        text = re.sub(r"(?<=[,.;:!?])(?=[^\W\d_])", " ", text)           # "Leben,mein"
        n = max(1, len(w["text"]))
        pos = 0
        for token in re.findall(r"\S+", text):
            start = w["text"].find(token[0], pos) if token else pos
            start = pos if start < 0 else start
            pos = start + len(token)
            cuts = [m.start() for m in re.finditer(r"[-‐–—]", token)]
            pieces, last = [], 0
            for c in cuts + [len(token)]:
                pieces.append((last, c))
                last = c + 1
            for k, (a, b) in enumerate(pieces):
                piece = token[a:b]
                if _core(piece):
                    x0 = w["x0"] + (start + a) / n * (w["x1"] - w["x0"])
                    x1 = w["x0"] + (start + b) / n * (w["x1"] - w["x0"])
                    out.append({"text": piece, "x0": x0, "x1": x1, "joined": joined or k > 0,
                                "gaps": [g for g in w.get("gaps", []) if x0 < g[0] < x1],
                                "height": w.get("height", 0)})
                    joined = False
                if k < len(pieces) - 1:
                    joined = True                     # a hyphen follows this piece
    return out, joined


def split_words(core, words):
    """Split a run of letters that is no word into words of the list. Preferred: as
    few letters as possible in no word, then few and long words ("recht als ein", not
    "rech tal sein"). One stretch that is no word is allowed (a name, an old form:
    "ännchen von", "auf uns zu schlahn") if it has four letters or more and the words
    around it are short ones. Returns the pieces, or None if the run is best left
    whole."""
    n = len(core)
    has_vowel = lambda w: any(c in VOWELS for c in w)
    best = {0: ((0, 0, 0), [])}                 # end -> ((unknown letters, pieces, -squares), pieces)
    for i in range(n):
        if i not in best:
            continue
        score, pieces = best[i]
        for j in range(i + 2, n + 1):
            piece = core[i:j]
            if not has_vowel(piece):
                continue
            known = piece in words
            if not known and (j - i < 4 or any(not k for _p, k in pieces)):
                continue                        # one unknown stretch at most
            new = (score[0] + (0 if known else j - i), score[1] + 1, score[2] - (j - i) ** 2)
            if j not in best or new < best[j][0]:
                best[j] = (new, pieces + [(piece, known)])
    if n not in best:
        return None
    pieces = best[n][1]
    if len(pieces) < 2:
        return None
    if any(not k for _p, k in pieces) and any(k and len(p) > 4 for p, k in pieces):
        return None                             # a long word next to a stranger: likely one compound
    return [p for p, _k in pieces]


def syllables(text):
    """Cut a word into its syllables: one per group of vowels; of the consonants
    between two groups the last one opens the next syllable (sch, ch, ck, ph, th and
    qu stay together). "Lebenschließt" must be parted into words before."""
    low = text.lower()
    groups, i = [], 0                        # (start, end) of each run of vowels
    while i < len(low):
        if low[i] in VOWELS:
            j = i
            while j < len(low) and low[j] in VOWELS:
                j += 1
            if not (low[i:j] == "u" and i > 0 and low[i - 1] == "q"):
                groups.append((i, j))
            i = j
        else:
            i += 1
    if len(groups) <= 1:
        return [text]
    cuts = []
    for (_a, end), (start, _b) in zip(groups, groups[1:]):
        between = low[end:start]
        if not between.isalpha():            # "du,mei": punctuation parts the syllables
            m = re.search(r"[^\W\d_]*$", between)
            cuts.append(end + m.start())
            continue
        keep = next((len(g) for g in ("sch", "ch", "ck", "ph", "th", "qu")
                     if between.endswith(g)), 1)
        cuts.append(start - min(keep, len(between)))
    return [text[a:b] for a, b in zip([0] + cuts, cuts + [len(text)])]


STRONG, WEAK, FAINT, SURE = 2.2, 1.8, 1.5, 3.0   # gap widths in typical letter gaps of the line


def part_words(f, wordset):
    """Where the words of a run of text begin (letter indices), from what the print
    shows: a capital after a small letter, and gaps wider than the gaps between the
    letters of the line (f["letter_gap"], their median):
      * 2.2 times as wide: a word space;
      * 1.8 times, if the run as a whole is no known word;
      * 1.5 times, if it leaves a known word on both sides.
    A boundary must leave a vowel on both sides and not part two vowels, and a known
    word is not parted into strangers, unless the gap is three letter gaps wide. A
    gap is a letter off at times, so a boundary may move by one letter where that
    makes more known words."""
    text = f["text"]
    n = len(text)
    bounds = {i for i in range(1, n) if text[i].isupper() and text[i - 1].islower()}
    unit, width = f.get("letter_gap") or 0, f["x1"] - f["x0"]
    known = lambda piece: len(_core(piece)) >= 2 and _core(piece) in wordset
    vowel = lambda piece: any(c in VOWELS for c in piece.lower())

    def pieces(bs):
        cuts = sorted(bs)
        return [text[a:b] for a, b in zip([0] + cuts, cuts + [n])]

    def fits(i, sure=False):
        if not (1 <= i <= n - 1 and text[i].isalpha() and text[i - 1].isalpha()):
            return False
        left = max([b for b in bounds if b < i], default=0)
        right = min([b for b in bounds if b > i], default=n)
        if not vowel(text[left:i]) or not vowel(text[i:right]):
            return False
        low = text.lower()
        if low[i] in VOWELS and low[i - 1] in VOWELS:
            return False
        if low[i - 1:i + 1] in ("ch", "ck") or low[i - 2:i + 1] == "sch" or low[i - 1:i + 2] == "sch":
            return False
        if sure:
            return True
        return not known(text[left:right]) or (known(text[left:i]) and known(text[i:right]))
    if unit and f.get("gaps") and n > 1:
        # where the letters stand: narrow and wide letters are not the same share of a word
        widths = [0.55 if c in "iljtfrI.,;:!'’-" else 1.5 if c in "mwMW" else
                  1.3 if c.isupper() else 1.0 for c in text]
        edges = [0.0]
        for w_ in widths:
            edges.append(edges[-1] + w_)

        def letter_at(x):
            share = (x - f["x0"]) / max(1.0, width) * edges[-1]
            return min(range(n + 1), key=lambda i: abs(edges[i] - share))
        def settle(at):
            """A gap may be a letter or two off: put the boundary where it makes the
            most known words."""
            rest = bounds - {at}

            def score(c):
                if c != at and (c in rest or not (1 <= c <= n - 1)):
                    return -1
                ps = pieces(rest | {c})
                return sum(known(p) for p in ps) if all(vowel(p) for p in ps) else -1
            best = max((at, at - 1, at + 1, at - 2, at + 2), key=lambda c: (score(c), -abs(c - at)))
            bounds.discard(at)
            bounds.add(best)
        cands = sorted((letter_at(gx), gw) for gx, gw in f["gaps"])
        whole_known = known(text)
        for at, gw in cands:
            if any(abs(at - b) <= 1 for b in bounds):
                continue                           # the gap of a boundary that is known already
            if not fits(at, gw >= SURE * unit):
                moved = next((c for c in (at - 1, at + 1) if fits(c, gw >= SURE * unit)), None)
                if moved is None or gw < STRONG * unit:
                    continue
                at = moved
            if gw >= STRONG * unit or (gw >= WEAK * unit and not whole_known):
                bounds.add(at)
                settle(at)
            elif gw >= FAINT * unit:
                for move in (0, -1, 1):
                    trial = bounds | {at + move}
                    if fits(at + move) and all(known(p) for p in pieces(trial)):
                        bounds.add(at + move)
                        break
    return sorted(bounds)


def line_syllables(words, wordset, open_before=False):
    """Words of a lyric line -> its syllables in order:
    [{"text", "x", "new_word"}], the problems met, and whether the line ends inside
    a word (a hyphen at its end)."""
    problems = []
    pieces, open_after = fragments(words)
    if pieces and open_before:
        pieces[0]["joined"] = True
    gaps = sorted(g[1] for w in words for g in w.get("gaps", []))
    letter_gap = max(1.0, gaps[len(gaps) // 2]) if gaps else 0
    out = []
    for f in pieces:
        text = f["text"]
        f["letter_gap"] = letter_gap
        cuts = part_words(f, wordset)
        done = 0
        for k, word in enumerate(text[a:b] for a, b in zip([0] + cuts, cuts + [len(text)])):
            syll = syllables(word)
            if len(syll) > 1 and wordset and _core(word) not in wordset:
                problems.append(f"'{word}' is no known word")
            for j, s in enumerate(syll):          # each syllable sits under its share of the piece
                x = f["x0"] + (done + len(s) / 2) / max(1, len(text)) * (f["x1"] - f["x0"])
                out.append({"text": s, "x": x,
                            "new_word": j == 0 and (k > 0 or not f["joined"])})
                done += len(s)
    return out, problems, open_after


def place_line(words, note_xs, wordset, open_before=False):
    """Words of one lyric line -> syllables on the notes above it.

    note_xs: x of every note that can carry a syllable, left to right. The text says
    how many syllables there are; where that is the number of notes they go one to
    one. Otherwise each syllable goes to a note near it, in order: notes may stay
    empty (a melisma) and, at a price, two syllables may share a note.
    Returns (syllables, problems, open): syllables = [{"note": index, "text",
    "syllabic"}], open = the line ends inside a word."""
    syll, problems, open_after = line_syllables(words, wordset, open_before)
    if not note_xs:
        return [], ["no notes above this line"], open_after
    n, m = len(syll), len(note_xs)
    if n == m:
        where = list(range(n))
    elif n:
        spacing = (note_xs[-1] - note_xs[0]) / max(1, m - 1) or 1.0
        inf = float("inf")
        cost = [[inf] * m for _ in range(n)]
        back = [[0] * m for _ in range(n)]
        for j in range(m):
            cost[0][j] = abs(syll[0]["x"] - note_xs[j])
        for i in range(1, n):
            best, arg = inf, 0                # best of cost[i-1][j'] for j' < j
            for j in range(m):
                if j and cost[i - 1][j - 1] < best:
                    best, arg = cost[i - 1][j - 1], j - 1
                here = abs(syll[i]["x"] - note_xs[j])
                share = cost[i - 1][j] + 1.5 * spacing      # two syllables on one note
                if best <= share:
                    cost[i][j], back[i][j] = best + here, arg
                else:
                    cost[i][j], back[i][j] = share + here, j
        j = min(range(m), key=lambda k: cost[n - 1][k])
        where = [0] * n
        for i in range(n - 1, -1, -1):
            where[i] = j
            j = back[i][j]
        shared = n - len(set(where))
        empty = m - len(set(where))
        if shared:
            problems.append(f"{shared} syllable(s) share a note with another: {n} syllables, {m} notes")
        if empty:
            problems.append(f"{empty} of {m} notes have no syllable ({n} syllables)")
    else:
        where = []
    out = []
    for i, (s, j) in enumerate(zip(syll, where)):
        begins = s["new_word"]
        ends = (i + 1 == n and not open_after) or (i + 1 < n and syll[i + 1]["new_word"])
        kind = {(True, True): "single", (True, False): "begin",
                (False, False): "middle", (False, True): "end"}[(begins, bool(ends))]
        if out and out[-1]["note"] == j:      # two syllables on one note are sung as one
            out[-1]["text"] += ("" if not begins else " ") + s["text"]
            if ends:
                out[-1]["syllabic"] = "end" if out[-1]["syllabic"] in ("begin", "middle") else "single"
            continue
        out.append({"note": j, "text": s["text"], "syllabic": kind})
    return out, problems, open_after
