# omr-service

A web service that turns photos or scans of sheet music into MusicXML and LilyPond, with
a list of the places that should be double-checked. The heavy work runs on
[music-farm](../music-farm). The design, the trial that shaped it and the milestones
are in [DESIGN.md](DESIGN.md).

Licence: AGPL-3.0-or-later (see `LICENSE`); the engines it runs, homr and Audiveris, are
AGPL too.

## Layout

| Path | What |
|---|---|
| `omrpipe/` | The pipeline package: one command per stage or tool. Standard library only so far. |
| `omrsvc/` | The service (not started). |
| `bench/` | Test cases with known facts, the runner, and the recorded results. |
| `tests/` | Unit tests. |

The engines live next to this repository: `../homr`, `../audiveris`,
`../partitur/BWV248/gemeinfrei/scripts/e11_homr_check.py`. Engine changes for this
project are on the branch `omr-service` of each; for homr that branch is checked out in
`../homr-omr-service`.

## Bench

```sh
../work/venv/bin/python -I bench/run.py                 # all cases, homr from ../homr
HOMR_SRC=../homr-omr-service ../work/venv/bin/python -I bench/run.py --force
../work/venv/bin/python -I bench/run.py aennchen        # one case, nothing recorded
```

`bench/cases.json` lists the cases: the page image, what is printed on it (bars, staves,
systems, key, time, clefs), and for some a hand-made transcription. A full run of a
committed engine version writes `bench/results/<engine>@<version>.md` and `.json`;
these hold no times or host names, so a change in the numbers shows as a diff. Engine
output is kept in `bench/out/`, outside git.

Recorded so far: [homr@5949126502](bench/results/homr@5949126502.md), the six photos of
`../singakademie/lieder/photo/`. One page takes 9 to 16 seconds on 16 cores.

Tools:

```sh
python3 -m omrpipe describe FILE.musicxml       # parts, bars, key, clefs, unusual barlines
python3 -m omrpipe compare TRUTH.ly FILE.musicxml --staves "SVar,AVar;TVar,BVar"
```

`compare` reads simple hand-made LilyPond files (one `\relative` variable per voice; see
`omrpipe/lytruth.py` for what it covers) and reports, per staff and per voice line, the
notes that match and the bars that differ.

## Tests

```sh
python3 -m unittest discover -s tests
```

## Status

Milestone 0 (bench first), partly done:

- Done: the six photo cases, the comparison tools, the first recorded results.
- Open: BWV 248 pages as regression cases; pages from the synthetic corpus and their
  degraded variants; the vote-grouping test on existing BWV readings; trying upstream's
  newer homr model (H7); the lyric measure (the trial's 97 % of letters is not yet a
  bench number).

Milestone 1 (skeleton), started:

- homr branch `omr-service`: one `<attributes>` element per place and children in schema
  order. With it `musicxml2ly` gives Ännchen the right clefs; the bench numbers are
  unchanged and two runs are byte-identical.
- Open: everything else (service, farm stages, assemble, review list).
