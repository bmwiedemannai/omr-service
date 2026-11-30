"""reader: the map reader (E11c) as a second opinion on every bar of the reading.

usage: omrpipe reader --job DIR [--model PATH] [--threads N] [--key FIFTHS]

Runs after assemble: partitur's e11c_jobread.py reads every staff of the job's pages
(detector v5 class maps -> reader) and compares its bars with the reading's, from
out/manifest.json (the same file the checker reads). It writes out/reader.json: per bar
of the manifest whether the reader agrees, its reading, whether its own bar fills the
metre, and its confidence. review and `work rows` read it (risk.load_reader); a bar the
reader has no word on gets no reader sign.

The reader takes its own clef and the key of the job (job.json "key", written by
`omrpipe work job` from the work manifest) or --key, else the reading's key. Measured on
BWV 248 held-out pages (bga, sibley) with the movement's key: 110 of 116 bars homr has
wrong are marked by disagreement, 74 of 1,145 right ones; with the reading's key 69 of
116 (the reader then copies a misread key signature).

The script and its Python: OMRPIPE_READER (default partitur's scripts next to this
checkout), OMRPIPE_READER_PYTHON (default this Python). Deterministic on one CPU family.
"""
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.normpath(os.path.join(HERE, "..", "..", "partitur", "BWV248", "gemeinfrei",
                                       "scripts", "e11c_jobread.py"))


def main(job_dir, model=None, threads=4, cache=None, key=None):
    """key: the key signature (fifths) the reader's staff positions are read in; default
    the job's "key" (a work's movement, written by `omrpipe work job`), else the
    reading's. The reader's own clef is used (see e11c_jobread.py)."""
    out = os.path.join(job_dir, "out")
    if key is None:
        try:
            with open(os.path.join(job_dir, "job.json"), encoding="utf-8") as f:
                key = json.load(f).get("key")
        except (OSError, ValueError):
            key = None
    manifest = os.path.join(out, "manifest.json")
    if not os.path.exists(manifest):
        print(f"{manifest}: missing; run assemble first", file=sys.stderr)
        return 2
    script = os.environ.get("OMRPIPE_READER", SCRIPT)
    python = os.environ.get("OMRPIPE_READER_PYTHON", sys.executable)
    cmd = [python, "-I", script, "--manifest", manifest, "--out", os.path.join(out, "reader.json"),
           "--threads", str(threads)]
    if model:
        cmd += ["--model", model]
    if cache:
        cmd += ["--cache", cache]
    if key is not None:
        cmd += ["--key", str(key)]
    env = dict(os.environ, OMP_NUM_THREADS=str(threads), OPENBLAS_NUM_THREADS=str(threads),
               MKL_NUM_THREADS=str(threads))
    return subprocess.run(cmd, env=env).returncode
