"""adapt: the map reader fine-tuned on the document itself (E15), one source of a work.

usage: omrpipe work adapt WORK.json SOURCE [MOVEMENT ...]

Runs after the reader step (`omrpipe work run` of the source's movements), on all of
the source's movements that have a reading, a checker result and the reader's word
(out/score.musicxml, out/bars.json, out/manifest.json, out/reader.json), or on the
ones named:

1. Gold bars, chosen here without a truth: homr read the bar and it is shown, it has
   notes and they fill the metre (the movement's time, else the most frequent bar
   length), the checker raised no flag on it other than e11.unsure, review gave it no
   attr.clef_differs, and the map reader reads the same notes with a bar that fills
   the metre too. Two different readers agreeing with nothing against them were wrong
   in 0.2-1 % of such bars (BWV 248 held-out, Ricordi; log 30 Nov 2026). Fewer than
   MIN_GOLD such bars: no adaptation (30 bars gave little on BWV 248, 300 most of the
   gain), and the summary says so. At most MAX_BARS of them are trained on (a seeded
   choice of staves in e11c_finetune.py).
2. The fine-tune: partitur's e11c_adapt.py `plan` as one task of the engine e11-adapt
   (music-farm, CPU, THREADS threads; local where the service configuration says so),
   on the source directory work/SOURCE: labels from the chosen bars (detector maps of
   every page, constrained decoding of every staff), STEPS steps from the job's reader
   (default reader v4), then the reader again on every movement with the adapted model
   and the job's own reader arguments, and the style of the print (e11c_adapt_style.py:
   staff space, line/stem/beam thickness, head sizes, hollow-head slit and outlines,
   ink). Deterministic: one process, fixed threads, seeded batches, servers of one CPU
   family; the model file carries no times.
3. Per movement: out/reader.base.json keeps the reader's word before, the adapted
   word becomes out/reader.json (a bar whose word changed carries "before"), then
   review and `work bars` run again; unless the guard rejects the adapted reader for
   the whole source (below), and the word before stays.

The guard (a reader trained on homr's bars may learn to copy homr's errors). The bars
trained on agreed already, so adaptation cannot turn them; copying would show as bars
the reader differed on before and agrees on now ("newly agreed") among bars where homr
is wrong. Without a truth those are found more often where the checker flags homr's
reading: a reader that fixes its own errors turns flagged and unflagged disagreements
alike, a reader that copies homr turns flagged ones more. So the adapted reader is
rejected for the source when the share of flagged disagreements it turns exceeds the
share of unflagged ones it turns, beyond chance (the lower end of the 95 % interval of
the flagged share above the unflagged share). Measured on Ricordi (7 movements, truth
for the choir): 36 newly agreed bars, all of them right in the truth; flagged 22 of 118
turned, unflagged 14 of 38: accepted. A per-bar guard (keep "differs" on a newly agreed
bar with a checker flag, a bar not filling the metre, a clef not the manifest's or a
doubtful homr note) was tried first: it held 27 of the 36, all right bars, and marked
76 right bars instead of 56 (69 before): not used. adapt/adapt.json lists every newly
agreed bar for an audit.

Hard print: after the adaptation, a source of which more than HARD_PRINT of the bars
with notes are marked is called a hard print in adapt/adapt.json and in every
movement's review summary ("hard print: X % of bars marked", with a 95 % interval).
review.py makes the same statement from its own marks, adaptation or not. Above REENTER
(0.60) the statement adds "re-enter by hand or seek another scan" ("reenter" in the
marked_share record, with "sure" when the whole interval lies above the rule): a review
of most of the bars costs about what entering them does.

Budget per source, stated: at most MAX_BARS gold bars, STEPS steps, THREADS threads, one
task; measured 1 Dec 2026 on 16 Zen 2 threads (bmw1): the label pass (a detector pass of
every page, a free and a constrained reading of every staff) 401 s wall / 1.5 core-hours
for Ricordi (41 pages) and 1,824 s / 6.9 core-hours for the Requiem (127 pages, 9 staffs
a page); training 927 s / 2.9 core-hours; reading every movement again 145 s / 0.5
core-hours for Ricordi, 3,564 s / 15 core-hours for the Requiem (maps cached); the style 7 s. adapt/run/cost.json has what each run took (it
is the one file with times; everything else is the same bytes on a rerun: two runs on
bmw1 gave the same model, readings, reviews and work-bars). Without a truth nothing here
is calibrated: the marks are the risk model's, the adaptation only changes the reader's
word.
"""
import json
import math
import os
import shutil
import sys
import threading
from collections import Counter
from fractions import Fraction

from .risk import MARK_RISK

MIN_GOLD = 100            # fewer gold bars: not adapted (Ricordi m. 1 alone, 104 bars, gained)
MAX_BARS = 300            # gold bars trained on at most
STEPS = 300
THREADS = 16
SEED = 0
HARD_PRINT = 0.30         # marked share above which a source is a hard print (see review.py).
                          # Marked shares of bars with notes, 1 Dec 2026, with the reader step:
                          # born-digital Gloria scores 0-2 %, Ricordi's engraved vocal score 12 %
                          # (95 % interval 10-14 %; 11 % after adaptation), Taize phone photos
                          # 24 % (21-26 %), the Requiem's 1-bit scan 68 % (67-69 %), the
                          # hand-copied Gloria 97 % (stored, no reader). 0.30 lies above the
                          # interval of every source a review of the marks is worth doing on,
                          # and far below the two that need re-entering rather than review
HARD_PRINT_MIN = 30       # fewer bars with notes: too few to call the print hard or not
REENTER = 0.60            # marked share (after the adaptation, where it ran) above which the
                          # statement at onboarding is "re-enter by hand or seek another scan"
                          # (plan rev 4, R3, proposed): a review of most bars costs about what
                          # entering them does. 2 Dec 2026: the Requiem's 1-bit scan 69 % after
                          # adaptation (95 % interval 68-71 %), the hand-copied Gloria 97 % above
                          # it; Taize photos 24 %, Ricordi 11-14 % far below
REENTER_ADVICE = "re-enter by hand or seek another scan"
ENGINE = "e11-adapt"
CLEFS = {"G2", "G2-8", "F4", "C1", "C3", "C4"}      # clefs the reader can write (e11c_adapt.CLEF)


def _load(path, default=None):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def _dump(obj, path):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, indent=1, sort_keys=True, ensure_ascii=False)
        f.write("\n")
    os.replace(tmp, path)


def bar_length(notes):
    """work-bars notes ["onset:Pitch/dur", ...] -> the end of the last note (as
    e11c_adapt.bar_length)."""
    end = Fraction(0)
    for n in notes:
        on, rest = n.split(":")
        end = max(end, Fraction(on) + Fraction(rest.split("/")[1]))
    return end


def metre(movement, bars_by_part):
    """The bar length in quarters: the movement's time, else the most frequent one."""
    if movement.get("time") and "/" in movement["time"]:
        num, den = (int(x) for x in movement["time"].split("/"))
        return Fraction(4 * num, den), "manifest"
    lens = Counter(bar_length(b["notes"]) for bars in bars_by_part.values()
                   for b in bars if b.get("notes"))
    return (lens.most_common(1)[0][0] if lens else Fraction(4)), "most frequent"


def wilson(k, n, z=1.96):
    """95 % interval of a share k / n."""
    if not n:
        return [0.0, 1.0]
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return [round(max(0.0, c - h), 4), round(min(1.0, c + h), 4)]


def hard_print(marked, bars):
    """The hard-print statement for `marked` of `bars` bars with notes."""
    share = marked / bars if bars else 0.0
    lo, hi = wilson(marked, bars)
    out = {"marked": marked, "bars_with_notes": bars, "marked_share": round(share, 4),
           "ci95": [lo, hi], "threshold": HARD_PRINT, "hard_print": bool(bars and share > HARD_PRINT)}
    if bars < HARD_PRINT_MIN:
        out.update({"hard_print": None, "sure": False,
                    "why": f"{bars} bars with notes, fewer than {HARD_PRINT_MIN}: too few to say"})
    elif out["hard_print"]:
        out["sentence"] = f"hard print: {100 * share:.0f} % of bars marked"
        out["sure"] = bool(lo > HARD_PRINT)
        if share > REENTER:
            # the rule of the onboarding; "sure" when the whole 95 % interval is above it
            out["reenter"] = {"threshold": REENTER, "sure": bool(lo > REENTER),
                              "advice": REENTER_ADVICE + ("" if lo > REENTER else
                                                          f" (not sure: 95 % interval "
                                                          f"{100 * lo:.0f}-{100 * hi:.0f} %, "
                                                          f"rule {100 * REENTER:.0f} %)")}
    else:
        out["sure"] = bool(hi <= HARD_PRINT)
    return out


def gold_bars(work, mvt, wb, reader):
    """{part id: [bar, ...]} of the gold bars of one movement, and counts of why the
    others are not (see the module doc)."""
    movement = next((m for m in work.get("movements", []) if m.get("nr") == int(mvt)), {})
    bar_q, how = metre(movement, wb)
    why = Counter()
    gold = {}
    for pi, part in enumerate(work["parts"]):
        if part.get("clef") not in CLEFS or part.get("voices", 1) > 2:
            continue
        for b in wb.get(part["id"], []):
            if not b.get("shown", True) or not b.get("notes"):
                continue
            why["bars_with_notes"] += 1
            marks = b.get("marks") or []
            r = reader.get((pi + 1, b["bar"]))
            if [m for m in marks if m.startswith("e11.") and m != "e11.unsure"]:
                why["checker_flag"] += 1
            elif "attr.clef_differs" in marks:
                why["clef_differs"] += 1
            elif bar_length(b["notes"]) != bar_q:
                why["does_not_fill"] += 1
            elif r is None:
                why["no_reader_word"] += 1
            elif not r["agrees"]:
                why["reader_differs"] += 1
            elif r.get("fill_ok") is False:
                why["reader_fill_bad"] += 1
            else:
                why["gold"] += 1
                gold.setdefault(part["id"], []).append(b["bar"])
    return gold, dict(why), {"bar_quarters": str(bar_q), "from": how}


def _jobs(work, source, mvts):
    from .work import job_dir
    names = mvts or sorted(work["sources"][source]["movements"], key=int)
    out = []
    for m in names:
        d = job_dir(work, source, m)
        need = [os.path.join(d, "job.json")] + [os.path.join(d, "out", f) for f in
                                                ("score.musicxml", "bars.json", "manifest.json")]
        if all(os.path.exists(p) for p in need) and (
                os.path.exists(os.path.join(d, "out", "reader.json"))
                or os.path.exists(os.path.join(d, "out", "reader.base.json"))):
            out.append((int(m), d))
        elif mvts:
            raise SystemExit(f"{d}: no reading, manifest or reader output; run `work run` first")
    return out


def _base_reader(job):
    """The reader's word before any adaptation (kept as out/reader.base.json)."""
    out = os.path.join(job, "out")
    base = os.path.join(out, "reader.base.json")
    if not os.path.exists(base):
        shutil.copyfile(os.path.join(out, "reader.json"), base)
    return base


def _upload_files(src_dir, job):
    """The files of a job the plan task reads, relative to the source directory."""
    from .reader import task_args
    rel = os.path.relpath(job, src_dir)
    files = [os.path.join(rel, "job.json")] + [os.path.join(rel, "out", f) for f in
                                               ("work-bars.json", "manifest.json")]
    spec = _load(os.path.join(job, "job.json"), {})
    for page in spec.get("pages", []):
        for take in page.get("takes", [])[:1]:
            for k in ("image", "layout"):
                if take.get(k) and os.path.exists(os.path.join(job, take[k])):
                    files.append(os.path.join(rel, take[k]))
    args = task_args(job, THREADS)
    files += [os.path.join(rel, p) for p in args if not p.startswith("-")
              and os.path.exists(os.path.join(job, p)) and os.path.isfile(os.path.join(job, p))
              and p.startswith(("out" + os.sep, "page" + os.sep))]
    return sorted(set(os.path.normpath(f) for f in files))


def reader_args(job):
    """e11c_jobread.py arguments of the job's reader step (omrpipe.reader.task_args)
    without the file list."""
    from .reader import task_args
    args = task_args(job, THREADS)
    keep, i = [], 0
    while i < len(args):
        if args[i].startswith("--"):
            keep += args[i:i + 2]
            i += 2
        else:
            i += 1
    return keep


def _flagged(marks):
    return bool([m for m in marks or [] if m.startswith("e11.") and m != "e11.unsure"])


def merge(job, work, base_path, adapted_path):
    """out/reader.json from the adapted word (a changed bar carries "before"); counts for
    the guard: of the bars with notes the reader differed on before, flagged by the
    checker or not, how many it agrees on now; the newly agreed bar ids."""
    base_raw = _load(base_path)
    new_raw = _load(adapted_path)
    wb = _load(os.path.join(job, "out", "work-bars.json"), {})
    ids = [p["id"] for p in work["parts"]]
    c = Counter()
    newly = []
    bars = {}
    for key, new in sorted(new_raw.get("bars", {}).items()):
        part, _staff, bar = key.split("/")
        pi, bi = int(part[1:]) - 1, int(bar[1:])
        row = (wb.get(ids[pi], []) + [{}] * bi)[bi - 1] if pi < len(ids) else {}
        old = base_raw.get("bars", {}).get(key)
        entry = dict(new)
        if old is not None:
            if old["agrees"] != new["agrees"]:
                entry["before"] = {k: old.get(k) for k in ("agrees", "reading", "fill_ok")}
            if row.get("notes") and not old["agrees"]:
                kind = "flagged" if _flagged(row.get("marks")) else "unflagged"
                c[f"differs_before_{kind}"] += 1
                if new["agrees"]:
                    c[f"newly_agreed_{kind}"] += 1
                    newly.append(key)
            if row.get("notes") and old["agrees"] and not new["agrees"]:
                c["newly_differs"] += 1
            c["fill_bad_before"] += old.get("fill_ok") is False
        c["fill_bad_after"] += new.get("fill_ok") is False
        c["bars"] += 1
        bars[key] = entry
    out = dict(new_raw, bars=dict(sorted(bars.items())),
               adapted={"model_sha256": new_raw.get("model_sha256"),
                        "base_model_sha256": base_raw.get("model_sha256")})
    _dump(out, os.path.join(job, "out", "reader.json"))
    return dict(c), newly


def guard(c):
    """The source-level decision on the summed counts of merge (module doc)."""
    fk, fn = c.get("newly_agreed_flagged", 0), c.get("differs_before_flagged", 0)
    uk, un = c.get("newly_agreed_unflagged", 0), c.get("differs_before_unflagged", 0)
    f_lo, f_hi = wilson(fk, fn)
    u_share = uk / un if un else 0.0
    reject = bool(fn and fk and f_lo > u_share)
    return {"flagged_turned": [fk, fn], "flagged_ci95": [f_lo, f_hi],
            "unflagged_turned": [uk, un], "unflagged_ci95": list(wilson(uk, un)),
            "accepted": not reject,
            "why": ("the adapted reader turns flagged disagreements into agreement more often "
                    "than unflagged ones, beyond chance: it may copy homr's errors" if reject else
                    "flagged disagreements are not turned more often than unflagged ones")}


def marked_share(job):
    """(marked, bars with notes) over the job's work-bars (risk from MARK_RISK on)."""
    wb = _load(os.path.join(job, "out", "work-bars.json"), {})
    n = k = 0
    for bars in wb.values():
        for b in bars:
            if b.get("notes") and b.get("shown", True):
                n += 1
                k += (b.get("risk") or 0) >= MARK_RISK
    return k, n


def run_plan(src_dir, plan_rel, files, config=None, cancel=None):
    """The e11-adapt task through the service's runner (farm or local)."""
    from omrsvc import config as svc_config, runner
    path = config or os.path.expanduser(os.environ.get(
        "OMR_SERVICE_CONF", "~/.config/omr-service/omr-service.conf"))
    cfg = svc_config.Config(path, need_users=False)
    if ENGINE not in cfg.engines:
        return {plan_rel: f"no engine {ENGINE} in {path}"}
    args = ["plan", "--plan", plan_rel, "--out", "adapt/run", "--threads", str(THREADS)] + files
    stage = runner.Stage("adapt", ENGINE, args, [plan_rel], ["adapt/run/done.json"])
    return runner.run_stage(cfg, src_dir, stage, cancel or threading.Event())


def adapt(work, source, mvts=None, config=None, manifest=None):
    from . import review as review_mod
    from .risk import load_reader
    from .work import bars as work_bars
    jobs = _jobs(work, source, mvts)
    if not jobs:
        print(f"{source}: no movement with a reading and the reader's word", file=sys.stderr)
        return 2
    src_dir = os.path.dirname(jobs[0][1])
    adir = os.path.join(src_dir, "adapt")
    os.makedirs(adir, exist_ok=True)
    summary = {"version": 1, "source": source, "movements": [m for m, _ in jobs],
               "rule": "gold: homr shown, notes fill the metre, no checker flag but e11.unsure, "
                       "no attr.clef_differs, map reader agrees with a full bar",
               "min_gold": MIN_GOLD, "max_bars": MAX_BARS, "steps": STEPS,
               "threads": THREADS, "seed": SEED, "per_movement": {}}
    gold_all, why_all, plan_jobs, files = {}, Counter(), [], []
    before = [0, 0]
    for mvt, job in jobs:
        # the state before adaptation, again from the reader's word before it (a rerun
        # chooses the same gold bars and counts the same marks before)
        shutil.copyfile(_base_reader(job), os.path.join(job, "out", "reader.json"))
        review_mod.review(job)
        work_bars(work, source, mvt)
        reader = load_reader(os.path.join(job, "out"))
        wb = _load(os.path.join(job, "out", "work-bars.json"), {})
        gold, why, bar_q = gold_bars(work, mvt, wb, reader)
        tag = f"{source}-m{mvt:02d}"
        if gold:
            gold_all[tag] = {p: sorted(b) for p, b in sorted(gold.items())}
        why_all.update(why)
        k, n = marked_share(job)
        before[0] += k
        before[1] += n
        summary["per_movement"][str(mvt)] = {"gold": why.get("gold", 0), "why_not": why,
                                             "metre": bar_q, "marked_before": [k, n]}
        rel = os.path.relpath(job, src_dir)
        plan_jobs.append({"dir": rel, "tag": tag, "reader_args": reader_args(job)})
        files += _upload_files(src_dir, job)
    summary["gold"] = sum(len(b) for parts in gold_all.values() for b in parts.values())
    summary["why_not_gold"] = dict(sorted(why_all.items()))
    summary["before"] = hard_print(*before)
    spec = _load(os.path.join(jobs[0][1], "job.json"), {})
    if summary["gold"] < MIN_GOLD:
        summary.update({"adapted": False, "reason": f"{summary['gold']} gold bars, fewer than "
                        f"{MIN_GOLD}: too few to adapt to"})
        summary["after"] = summary["before"]
        _dump(summary, os.path.join(adir, "adapt.json"))
        print(f"{source}: not adapted ({summary['reason']}); "
              f"{summary['before']['marked_share'] * 100:.1f} % of bars marked"
              + (f"; {summary['before']['reenter']['advice']}"
                 if summary["before"].get("reenter") else ""))
        return 0
    shutil.copyfile(manifest or os.path.join(work["_dir"], "work.json"),
                    os.path.join(adir, "work.json"))
    plan = {"version": 1, "source": source, "work": "adapt/work.json", "jobs": plan_jobs,
            "gold": gold_all, "min_gold": MIN_GOLD, "max_bars": MAX_BARS, "steps": STEPS,
            "seed": SEED, **{k: spec[k] for k in ("detector", "reader_model") if spec.get(k)}}
    _dump(plan, os.path.join(adir, "plan.json"))
    done_path = os.path.join(adir, "run", "done.json")
    done = _load(done_path)
    if done is None or _load(os.path.join(adir, "run", "plan.sha"), "") != _plan_key(plan):
        shutil.rmtree(os.path.join(adir, "run"), ignore_errors=True)
        errors = run_plan(src_dir, "adapt/plan.json", ["adapt/work.json"] + files, config)
        if errors:
            for item, err in sorted(errors.items()):
                print(f"{src_dir}: adapt {item}: {err}", file=sys.stderr)
            summary.update({"adapted": False, "reason": "the e11-adapt task failed: "
                            + "; ".join(sorted(errors.values()))})
            summary["after"] = summary["before"]
            _dump(summary, os.path.join(adir, "adapt.json"))
            # no engine configured: the step is skipped, as the service skips a stage
            return 0 if all(e.startswith("no engine") for e in errors.values()) else 1
        done = _load(done_path)
        _dump(_plan_key(plan), os.path.join(adir, "run", "plan.sha"))
    summary["task"] = {k: done.get(k) for k in ("adapted", "reason", "gold_bars_labelled",
                                                "model_sha256", "init", "init_sha256", "detector",
                                                "detector_sha256", "real", "style", "reread")}
    if not done.get("adapted"):
        summary.update({"adapted": False, "reason": done.get("reason")})
        summary["after"] = summary["before"]
        _dump(summary, os.path.join(adir, "adapt.json"))
        print(f"{source}: not adapted ({done.get('reason')})")
        return 0
    after = [0, 0]
    tot = Counter()
    newly_all = {}
    merged = []
    for mvt, job in jobs:
        rel = os.path.relpath(job, src_dir)
        adapted = os.path.join(adir, "run", "reader", rel + ".json")
        if done.get("reread", {}).get(rel) != "ok" or not os.path.exists(adapted):
            summary["per_movement"][str(mvt)]["adapted"] = False
            continue
        shutil.copyfile(adapted, os.path.join(job, "out", "reader.adapted.json"))
        c, newly = merge(job, work, os.path.join(job, "out", "reader.base.json"), adapted)
        tot.update(c)
        if newly:
            newly_all[str(mvt)] = newly
        merged.append(mvt)
        summary["per_movement"][str(mvt)].update({"adapted": True, "counts": c})
    g = guard(tot)
    summary.update({"counts": dict(sorted(tot.items())), "guard": g,
                    "newly_agreed": newly_all})
    for mvt, job in jobs:
        if not g["accepted"] or mvt not in merged:
            shutil.copyfile(os.path.join(job, "out", "reader.base.json"),
                            os.path.join(job, "out", "reader.json"))
            summary["per_movement"][str(mvt)]["adapted"] = False
        review_mod.review(job)
        work_bars(work, source, mvt)
        k, n = marked_share(job)
        after[0] += k
        after[1] += n
        summary["per_movement"][str(mvt)]["marked_after"] = [k, n]
    summary["adapted"] = bool(g["accepted"] and merged)
    if not g["accepted"]:
        summary["reason"] = "rejected by the guard: " + g["why"]
    summary["after"] = hard_print(*after)
    if os.path.exists(os.path.join(adir, "run", "style.json")):
        summary["style"] = "adapt/run/style.json"
    _dump(summary, os.path.join(adir, "adapt.json"))
    hp = summary["after"]
    print(f"{source}: adapted on {done.get('real', {}).get('bars')} gold bars; marked "
          f"{100 * summary['before']['marked_share']:.1f} % -> {100 * hp['marked_share']:.1f} % "
          f"of {hp['bars_with_notes']} bars with notes; guard: flagged turned "
          f"{g['flagged_turned'][0]}/{g['flagged_turned'][1]}, unflagged "
          f"{g['unflagged_turned'][0]}/{g['unflagged_turned'][1]}, "
          f"{'accepted' if g['accepted'] else 'REJECTED'}"
          + (f"; {hp['sentence']}" if hp.get("sentence") else "")
          + (f"; {hp['reenter']['advice']}" if hp.get("reenter") else ""))
    return 0


def _plan_key(plan):
    import hashlib
    return hashlib.sha256(json.dumps(plan, sort_keys=True).encode()).hexdigest()
