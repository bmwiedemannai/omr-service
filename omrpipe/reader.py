"""reader: the map reader (E11c) as a second opinion on every bar of the reading.

usage: omrpipe reader --job DIR [--model PATH] [--det PATH] [--threads N] [--key FIFTHS]

Runs after assemble: partitur's e11c_jobread.py reads every staff of the job's pages
(detector class maps -> reader) and compares its bars with the reading's, from
out/manifest.json (the same file the checker reads; bars of rests only are listed apart
there, under "empty", and get a word too). It writes out/reader.json: per bar of the
manifest whether the reader agrees, its reading, whether its own bar fills the metre,
and its confidence; per page the staffs its finder saw that homr has none for
("missing") and the other way round ("extra"). review and `work rows` read it
(risk.load_reader); a bar the reader has no word on gets no reader sign.

The reader takes the clef of each part by the work manifest (job.json "part_clefs",
written by `omrpipe work job`), else its own clef, and the key of the job (job.json "key", written by
`omrpipe work job` from the work manifest) or --key, else the reading's key. Measured on
BWV 248 held-out pages (bga, sibley) with the movement's key: 110 of 116 bars homr has
wrong are marked by disagreement, 74 of 1,145 right ones; with the reading's key 69 of
116 (the reader then copies a misread key signature).

Models: job.json "reader_model" and "detector" (written by `omrpipe work job` from the
source of the work manifest, e.g. the photo detector for phone photos), paths absolute
or relative to the models' work directory (E11C_WORK); default the script's (reader v3,
detector v9gen2, one general detector for scans and photos). --model / --det override them.

The service runs the same command as its stage "reader" (engine e11-reader, local or on
the farm, see task_args); `omrpipe work run` does too. The script and its Python for
this command: OMRPIPE_READER (default partitur's scripts next to this checkout),
OMRPIPE_READER_PYTHON (default this Python). Deterministic on one CPU family.
"""
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.normpath(os.path.join(HERE, "..", "..", "partitur", "BWV248", "gemeinfrei",
                                       "scripts", "e11c_jobread.py"))


def part_clefs(spec):
    """"P1=G2,P5=C1,...": the clef of every part by the work manifest (job.json
    "part_clefs", in the order of the parts, P1 first), for the reader's --part-clefs.
    The reader reads old C clefs badly, as homr does; on the Requiem (30 Nov 2026) its
    own clef made it disagree with homr in 91 % of the choir bars, the manifest's in 73 %.
    Empty for a job without manifest clefs: the reader then takes its own."""
    return ",".join(f"P{i + 1}={c}" for i, c in enumerate(spec.get("part_clefs") or []) if c)


def task_args(job_dir, threads, model=None, det=None, key=None):
    """The arguments of e11c_jobread.py for a job, relative to the job directory: the
    manifest, the output, the job's key and models, and the page images and layout files
    the manifest names (so that a farm task uploads them)."""
    try:
        with open(os.path.join(job_dir, "job.json"), encoding="utf-8") as f:
            spec = json.load(f)
    except (OSError, ValueError):
        spec = {}
    key = spec.get("key") if key is None else key
    model = model or spec.get("reader_model")
    det = det or spec.get("detector")
    args = ["--manifest", "out/manifest.json", "--out", "out/reader.json", "--threads", str(threads)]
    if model:
        args += ["--model", model]
    if det:
        args += ["--det", det]
    if key is not None:
        args += ["--key", str(key)]
    clefs = part_clefs(spec)
    if clefs:
        args += ["--part-clefs", clefs]
    files = []
    try:
        with open(os.path.join(job_dir, "out", "manifest.json"), encoding="utf-8") as f:
            man = json.load(f)
    except (OSError, ValueError):
        man = {}
    for page in man.get("pages", []) + man.get("empty", []):
        image = os.path.normpath(os.path.join("out", page["image"]))
        for path in (image, os.path.splitext(image)[0] + ".layout.json"):
            if path not in files and os.path.exists(os.path.join(job_dir, path)):
                files.append(path)
    return args + sorted(files)


def main(job_dir, model=None, threads=4, cache=None, key=None, det=None):
    out = os.path.join(job_dir, "out")
    manifest = os.path.join(out, "manifest.json")
    if not os.path.exists(manifest):
        print(f"{manifest}: missing; run assemble first", file=sys.stderr)
        return 2
    script = os.environ.get("OMRPIPE_READER", SCRIPT)
    python = os.environ.get("OMRPIPE_READER_PYTHON", sys.executable)
    cmd = [python, "-I", script] + task_args(job_dir, threads, model, det, key)
    if cache:
        cmd += ["--cache", os.path.abspath(cache)]
    env = dict(os.environ, OMP_NUM_THREADS=str(threads), OPENBLAS_NUM_THREADS=str(threads),
               MKL_NUM_THREADS=str(threads))
    return subprocess.run(cmd, env=env, cwd=job_dir).returncode
