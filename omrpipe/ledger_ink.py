"""ledger_ink: the pixel ledger (E11d, "unexplained ink") as signs of the risk model.

usage: omrpipe ink --job DIR [--det PATH] [--threads N] [--cache DIR]

Runs after assemble, like `omrpipe reader`: partitur's e11_ink_ledger.py puts the
detector's components inside every bar of out/manifest.json against the reading's notes
there and writes out/ink.json; the fermatas of the reading go with it (out/ink-marks.json,
from out/score.musicxml). The script: OMRPIPE_INK (default partitur's scripts next to this
checkout), its Python OMRPIPE_READER_PYTHON (default this one). Per bar it gives signs such as ink.dot_unclaimed (an
augmentation dot right of a head the reading has undotted), ink.breve_mismatch,
ink.head_unclaimed, ink.unexplained (ink nothing claims) and ink.unsure (pixels the
detector is unsure of), each with its count, the detector's mean confidence of the
components behind it and their positions.

load_ink() turns out/ink.json into features per (part, bar) for risk.features (the row's
"ink"); a risk model without weights for them ignores them, so the stage changes no risk
until a model fitted with these signs is shipped (work/ink/risk_model.cand.json is a
candidate, not shipped). Opt-in, not part of `work run`.

Detector: job.json "detector", --det, else the script's (v9gen2); a model with a "noise"
class makes noise explained ink. Deterministic on one CPU family.
"""
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.normpath(os.path.join(HERE, "..", "..", "partitur", "BWV248", "gemeinfrei",
                                       "scripts", "e11_ink_ledger.py"))
SIGNS = ("ink.head_unclaimed", "ink.hollow_mismatch", "ink.breve_mismatch", "ink.flag_mismatch",
         "ink.dot_unclaimed", "ink.dot_missing", "ink.acc_unclaimed", "ink.rest_unclaimed",
         "ink.fermata_unclaimed", "ink.unexplained", "ink.unsure")


def marks(score_path):
    """{"P<part>/b<bar>": {"fermata": n}} of a MusicXML file (1-based), for the script."""
    from .risk import notations
    out = {}
    for (part, bar), notes in sorted(notations(score_path).items()):
        n = sum(1 for x in notes if x.get("fermata"))
        if n:
            out[f"P{part + 1}/b{bar + 1}"] = {"fermata": n}
    return out


def task_args(job_dir, threads, det=None):
    """The script's arguments for a job, relative to the job directory."""
    try:
        with open(os.path.join(job_dir, "job.json"), encoding="utf-8") as f:
            spec = json.load(f)
    except (OSError, ValueError):
        spec = {}
    det = det or spec.get("detector")
    args = ["--manifest", "out/manifest.json", "--out", "out/ink.json", "--threads", str(threads)]
    if os.path.exists(os.path.join(job_dir, "out", "ink-marks.json")):
        args += ["--marks", "out/ink-marks.json"]
    if det:
        args += ["--det", det]
    return args


def features(entry):
    """The risk features of one bar's ledger entry (one staff): every sign that fired."""
    if not entry or not entry.get("checked"):
        return {}
    return {name: 1.0 for name in sorted(entry.get("signs", {})) if name in SIGNS}


def load_ink(out_dir):
    """{(part, bar): {sign: 1.0}} from out/ink.json (1-based like bars.json rows); a part
    with several staffs gets the signs of any of them. {} when the ledger did not run."""
    path = os.path.join(out_dir, "ink.json")
    if not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    out = {}
    for key, value in sorted(data.get("bars", {}).items()):
        part, _staff, bar = key.split("/")
        out.setdefault((int(part[1:]), int(bar[1:])), {}).update(features(value))
    return out


def main(job_dir, threads=4, cache=None, det=None):
    out = os.path.join(job_dir, "out")
    if not os.path.exists(os.path.join(out, "manifest.json")):
        print(f"{os.path.join(out, 'manifest.json')}: missing; run assemble first", file=sys.stderr)
        return 2
    score = os.path.join(out, "score.musicxml")
    if os.path.exists(score):
        with open(os.path.join(out, "ink-marks.json"), "w", encoding="utf-8") as f:
            json.dump(marks(score), f, indent=0, sort_keys=True)
            f.write("\n")
    script = os.environ.get("OMRPIPE_INK", SCRIPT)
    python = os.environ.get("OMRPIPE_READER_PYTHON", sys.executable)
    cmd = [python, "-I", script] + task_args(job_dir, threads, det)
    if cache:
        cmd += ["--cache", os.path.abspath(cache)]
    env = dict(os.environ, OMP_NUM_THREADS=str(threads), OPENBLAS_NUM_THREADS=str(threads),
               MKL_NUM_THREADS=str(threads))
    return subprocess.run(cmd, env=env, cwd=job_dir).returncode
