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
| `omrsvc/` | The service: HTTP API, web UI, jobs in SQLite, the stage runner. Standard library only. |
| `omrpipe/` | The pipeline package: one command per stage or tool. Needs Pillow for `ingest` only. |
| `bin/` | `omr-service` and `omrpipe`, started from this checkout. |
| `dist/omr-service.conf.example` | The configuration, with comments. |
| `bench/` | Test cases with known facts, the runner, and the recorded results. |
| `tests/` | Unit tests and an end-to-end test of the service with stand-in engines. |

The engines live next to this repository: `../homr`, `../audiveris`,
`../partitur/BWV248/gemeinfrei/scripts/e11_homr_check.py`. Engine changes for this
project are on the branch `omr-service` of each; for homr that branch is checked out in
`../homr-omr-service`, so the main checkout and its farm deployment stay as they are.

## Running the service

```sh
mkdir -p ~/.config/omr-service
cp dist/omr-service.conf.example ~/.config/omr-service/omr-service.conf   # then add a user token
chmod 600 ~/.config/omr-service/omr-service.conf
bin/omr-service                     # http://127.0.0.1:8770/
```

Each `[engine NAME]` section says where that engine runs: `run = local` starts the
`local` command on this host, `run = farm` sends the stage through `music-farm map`.
Where music-farm is not installed as a command, set for example
`music_farm = env PYTHONPATH=/path/to/music-farm python3 -m music_farm.client`.

With a token:

```sh
T="Authorization: Bearer $TOKEN"; B=http://127.0.0.1:8770
ID=$(curl -s -H "$T" -X POST $B/v1/jobs -d '{"title": "Ännchen von Tharau", "layout": "choir"}' | jq .id)
curl -s -H "$T" -X PUT --data-binary @photo.jpg $B/v1/jobs/$ID/pages/1/takes/1
curl -s -H "$T" -X POST $B/v1/jobs/$ID/start
curl -s -H "$T" "$B/v1/jobs/$ID?wait=30"            # repeat until state is done or failed
curl -s -H "$T" -O $B/v1/jobs/$ID/result.zip
```

The API is listed at the top of `omrsvc/server.py`. A job's files are in
`DATA/jobs/<id>/` (layout at the top of `omrsvc/jobs.py`).

Known limits of the skeleton:
- There is one reader (homr). The list is ordered by its own signs of doubt and by the
  detector's findings; the numbers are an order, not probabilities.
- A second take of a page is read but not used.
- The web UI was checked for syntax only, not yet in a browser.
- A PDF engraved on the farm differs from one engraved here, because the hosts have
  different text fonts: the farm has LilyPond's first choice (C059, package
  `urw-base35-fonts-C059` with `-NimbusSans` and `-NimbusMonoPS`), this host does not.
  Within one host two runs are byte-identical.
- If the service is killed with SIGKILL, a local engine process it started keeps
  running to its end; a normal stop (SIGTERM) ends it and queues the job again.

## Bench

```sh
HOMR_SRC=../homr-omr-service ../work/venv/bin/python -I bench/run.py          # all cases, homr alone
../work/venv/bin/python -I bench/run.py --engine pipeline                     # homr with layout + assemble + review
../work/venv/bin/python -I bench/run.py aennchen                              # one case, nothing recorded
../work/venv/bin/python -I bench/lyrics.py                                    # the lyrics measure
../work/venv/bin/python -I bench/grouping/grouping_test.py                    # vote grouping on BWV readings
```

`bench/cases.json` lists the cases: the page image, what is printed on it (bars, staves,
systems, key, time, clefs), and for most a truth (a hand-made LilyPond file or a
notation file). A full run of a committed engine version writes
`bench/results/<engine>@<version>.md` and `.json`; these hold no times or host names,
so a change in the numbers shows as a diff. Engine output and generated images are kept
in `bench/out/`, outside git (`bench/make_cases.py` makes the images again).

Recorded:

| File | What |
|---|---|
| [pipeline@38e620987d](bench/results/pipeline@38e620987d-homr@2ea28773f2-e11@250308c61a.md) | homr with layout, assemble, the checker and review on all 23 cases: what the service returns for one page, and how well the bars with a sign of doubt match the wrong bars. |
| [homr@47a7dbf7df](bench/results/homr@47a7dbf7df.md) | The local homr branch on all 23 cases. Ännchen: 236 of 236 printed noteheads plus one phantom, 240 of 241 voice-line notes. |
| [homr@5949126502](bench/results/homr@5949126502.md) | The branch before the element-order change; same notes. |
| [homr@e719508810](bench/results/homr@e719508810.md) | Upstream homr with its newer model on the six photos: worse (Ännchen 177 of 241), so not adopted. |
| [lyrics-tesseract-5.5.4](bench/results/lyrics-tesseract-5.5.4.md) | Stock Tesseract on Ännchen's lyric bands: 96.8 % of the letters, 62.2 % of the words. |
| [grouping](bench/grouping/README.md) | Takes of one engine repeat their errors; the engine has to be the voting unit. |

Tools:

```sh
bin/omrpipe describe FILE.musicxml       # parts, bars, key, clefs, unusual barlines
bin/omrpipe compare TRUTH.ly FILE.musicxml --staves "SVar,AVar;TVar,BVar"
```

## Tests

```sh
python3 -W error -m unittest discover -s tests
```

## Status

- **Milestone 0 (bench first): done.** Open from it: seconds per page are printed, not
  recorded; there is no real phone photo with a second take yet.
- **Milestone 1 (skeleton): done except two engine items.** Still open from H4: octave
  clefs with a confidence and tuplet repair inside homr (no bench case needs them yet).
- **Milestone 2 (layout and checker): the layout half is done.**
  - homr (branch `omr-service`): `--write-layout` groups staffs into systems by the line
    that joins them, reads a page with changing staff counts in sections, and writes
    `<name>.layout.json`; every note carries homr's own signs of doubt.
  - The service joins the sections, looks up each bar's place from the layout file,
    writes `score.json` (what was inferred) and `manifest.json` (the checker's input),
    orders the review list by the reader's doubts and shows a crop of the page for each
    item. The job option `joins` (`{"5": [0, 2]}`: from bar 5 the staffs are parts 0 and
    2) overrides the guess at a change of staff count.
  - The three gates hold on the bench (engine `pipeline`): Ännchen's wrong bar is first
    on the list (10 of the 47 right staff-bars also carry a sign); "All mein Gedanken"
    has 13 bars; the exercises page reports a new piece.
  - The checker runs as the optional stage `check` (`[engine e11-check]`, locally; on the
    farm it would also need the page images sent along). Its findings are reasons with
    their place; a bar it compared with the page is listed as `vote.single_reading` with
    what it could not check, not as `vote.unverified`.
  - Open: barline types with a confidence (H6); drawing the detected systems on the
    progress page; cutting a page with two pieces in two; the detector on photos (its two
    models disagree on most heads of a phone photo); rhythm checks on two-voice staffs.
