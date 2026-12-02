"""checker: the arguments of the E11 checker stage (partitur's e11_homr_check.py
--manifest, engine e11-check) for a job.

Photo sources get the checker's photo mode: --photo (a column's own staff lines on a
tilted or curled staff, two voices' heads a second apart split in two) with the general
detector v9gen2 (PHOTO_MODEL, the reader's) instead of the L+M ensemble. Measured on the
Taize phone photos (R6, log 2 Dec 2026): the checker's flags on bars the reading has
right 65 % -> 18 %, marked share at risk 0.1 32.7 % -> 22.4 % (wrong bars left 25 -> 27;
at equal wrong bars left 32.0 -> 25.2 %, interval over songs [-13.7, +0.1] points). On
the bench, photo mode on all 26 cases changes only the real photo (aennchen); scans are
not photos and keep the L+M checker, so their numbers are unchanged.

A job is a photo job when job.json says "input": "photo" (`omrpipe work job` writes
it from the work manifest's source "kind": "photo"; any other kind gives "scan"); without it, when every
take's upload in in/ is a JPEG (what phones write; scanners and PDFs give PNG, TIFF or
PDF). Deterministic: the decision depends only on job.json and the uploads' first bytes.
"""
import glob
import json
import os

from .ingest import sniff

PHOTO_MODEL = "unet_det_N_v9gen2.pt"     # a file of the checker's model directory


def is_photo(job_dir):
    try:
        with open(os.path.join(job_dir, "job.json"), encoding="utf-8") as f:
            spec = json.load(f)
    except (OSError, ValueError):
        spec = {}
    said = spec.get("input")
    if said in ("photo", "scan"):
        return said == "photo"
    uploads = [t.get("upload") for p in spec.get("pages", []) for t in p.get("takes", [])]
    kinds = []
    for up in uploads:
        if not up:
            return False
        path = os.path.join(job_dir, up)
        if not os.path.exists(path):        # a work job names in/STEM.png; the file may be .jpg
            found = sorted(glob.glob(os.path.splitext(path)[0] + ".*"))
            if not found:
                return False
            path = found[0]
        with open(path, "rb") as f:
            kinds.append(sniff(f.read(16)))
    return bool(kinds) and all(k == "jpeg" for k in kinds)


def task_args(job_dir, threads):
    """e11-check's arguments for the job, relative to the job directory."""
    args = ["--threads", str(threads), "--manifest", "{}", "--out", "out/check.json"]
    if is_photo(job_dir):
        args += ["--photo", "--model", PHOTO_MODEL]
    return args
