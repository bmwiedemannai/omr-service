"""Is a truth file still what its source says? (omrpipe work truthcheck, and before
every `work score` / `work rows`.)

A truth file is generated: from a LilyPond file (`work lytruth`) or from two readings
and the bars settled by hand (`work truth`, truth/mNN.settled.json). The source gets
corrected, the generated file does not follow, and every score against it counts the
reader wrong where the truth is (Taizé, Dec 2026: 17 songs corrected in the .ly, the
truth directory the gates read was three weeks older). So:

  lytruth records the sha256 of the LilyPond file ("source_sha256"). A truth whose
  recorded hash is the file's hash is current. Else (another hash, or a truth made
  before the hash was recorded) the truth is made again in memory and compared: equal
  notes are current (a comment changed), anything else is stale.

  A truth with a settled file next to it (in the directory of the truth file, else in
  the work's truth/) must hold every settled bar, and the settled "variants" block
  where the settled file has one.

`require` is what score and rows call: a stale truth is refused, with the bars that
differ. OMRPIPE_STALE_TRUTH=ok turns the refusal into a warning (to score against an
old truth on purpose). A truth that cannot be checked (no LilyPond on this machine)
is used with a warning on stderr.

usage: omrpipe work truthcheck WORK.json all | MOVEMENT ... [--truth DIR]
  one line per truth that is stale, missing or could not be checked; exit 1 if any is
  stale. --truth: a directory of mNN.json other than WORK's truth/ (a copy).
"""
import hashlib
import json
import os
import sys

CONTENT = ("movement", "open", "parts", "sources", "variants")    # what a truth says


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def describe(path, work=None):
    """What a result file says about the truth it was scored against (the file as seen
    from the work's directory: no path of this machine in a result)."""
    return {"file": os.path.relpath(path, work["_dir"]) if work else path, "sha256": sha256_file(path)}


def _load(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _differing(old, new):
    """Where two truths differ, as short texts."""
    out = []
    for key in CONTENT:
        if key != "parts" and old.get(key) != new.get(key):
            out.append(key)
    for part in sorted(set(old.get("parts", {})) | set(new.get("parts", {}))):
        a, b = old.get("parts", {}).get(part), new.get("parts", {}).get(part)
        if a is None or b is None:
            out.append(f"{part}: only in the {'source' if a is None else 'truth file'}")
        elif len(a) != len(b):
            out.append(f"{part}: {len(a)} bars in the truth file, {len(b)} in the source")
        else:
            out += [f"{part} {x['bar']}" for x, y in zip(a, b) if x != y]
    return out


def _settled(work, path, data):
    """The settled bars and variants a truth file must hold: [] or what differs."""
    name = os.path.basename(path)[:-len(".json")] + ".settled.json"
    for folder in (os.path.dirname(os.path.abspath(path)), os.path.join(work["_dir"], "truth")):
        if os.path.exists(os.path.join(folder, name)):
            settled = _load(os.path.join(folder, name))
            break
    else:
        return []
    out = []
    for part, bars in sorted(settled.items()):
        if part == "variants":
            continue
        rows = {str(r["bar"]): r for r in data.get("parts", {}).get(part, [])}
        out += [f"{part} {n} (settled)" for n, entry in sorted(bars.items(), key=lambda kv: int(kv[0]))
                if n not in rows or rows[n]["notes"] != sorted(entry["notes"])]
    # a settled file without "variants" leaves them to another source (a variants file
    # of the work, written into the truth files by its own tool, which has its own check)
    if "variants" in settled and settled["variants"] != data.get("variants", {}):
        out.append("variants (settled)")
    return out


def status(work, mvt, path=None):
    """{"status": "ok" | "stale" | "missing" | "unchecked", "why": text, "differs": [...]}
    for the truth of a movement (path: another file than the work's truth/mNN.json)."""
    from . import work as work_
    path = path or os.path.join(work["_dir"], "truth", f"m{int(mvt):02d}.json")
    if not os.path.exists(path):
        return {"status": "missing", "why": "no truth file", "differs": []}
    data = _load(path)
    differs = _settled(work, path, data)
    if differs:
        return {"status": "stale", "why": "the settled file has other bars", "differs": differs}
    movement = next((x for x in work.get("movements", []) if x["nr"] == int(mvt)), {})
    spec = movement.get("ly")
    if not spec or [spec["file"]] != data.get("sources"):
        return {"status": "ok", "why": "no LilyPond source", "differs": []}
    source = os.path.join(work["_dir"], spec["file"])
    if not os.path.exists(source):
        return {"status": "unchecked", "why": f"{spec['file']} is not here", "differs": []}
    recorded = data.get("source_sha256", {}).get(spec["file"])
    if recorded and recorded == sha256_file(source):
        return {"status": "ok", "why": "source hash", "differs": []}
    try:
        new = work_.lytruth_data(work, mvt)
    except (OSError, ValueError) as e:        # no LilyPond here, or it cannot read the file
        return {"status": "unchecked", "why": f"{spec['file']} could not be read again: "
                f"{str(e).splitlines()[0] if str(e) else type(e).__name__}", "differs": []}
    differs = _differing(data, new)
    if differs:
        return {"status": "stale", "why": f"{spec['file']} gives other notes", "differs": differs}
    return {"status": "ok", "why": "made again, same notes"
            + (" (the file changed, not its notes)" if recorded else ""), "differs": []}


def require(work, mvt, path):
    """score and rows: no numbers against a stale truth."""
    got = status(work, mvt, path)
    if got["status"] == "ok":
        return got
    text = (f"truth {path}: {got['status']}, {got['why']}"
            + (f" ({len(got['differs'])}: {', '.join(got['differs'][:12])}"
               f"{' ...' if len(got['differs']) > 12 else ''})" if got["differs"] else ""))
    if got["status"] == "stale" and os.environ.get("OMRPIPE_STALE_TRUTH") != "ok":
        raise SystemExit(text + "\nmake the truth again (omrpipe work lytruth / truth), or set "
                         "OMRPIPE_STALE_TRUTH=ok to score against it as it is")
    print("warning: " + text, file=sys.stderr)
    return got


def main(work, names, truth_dir=None):
    numbers = [int(n) for n in names] if names != ["all"] else sorted(
        {x["nr"] for x in work.get("movements", []) if x.get("ly")}
        | {int(f[1:-5]) for f in os.listdir(truth_dir or os.path.join(work["_dir"], "truth"))
           if f.startswith("m") and f.endswith(".json") and f[1:-5].isdigit()}
        if os.path.isdir(truth_dir or os.path.join(work["_dir"], "truth")) else set())
    counts = {}
    for nr in numbers:
        path = os.path.join(truth_dir, f"m{nr:02d}.json") if truth_dir else None
        got = status(work, nr, path)
        counts[got["status"]] = counts.get(got["status"], 0) + 1
        if got["status"] != "ok":
            print(f"m{nr:02d}: {got['status']}, {got['why']}"
                  + (f": {', '.join(got['differs'])}" if got["differs"] else ""))
    print(f"{truth_dir or os.path.join(work['_dir'], 'truth')}: "
          + ", ".join(f"{k} {n}" for k, n in sorted(counts.items())))
    return 1 if counts.get("stale") else 0
