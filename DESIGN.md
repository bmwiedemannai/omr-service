# Design: `omr-service`, a web OMR service backed by music-farm (rev 4)

## Context
You want a small web service for yourself and a few trusted users:
- **Input:** photos or scans of arbitrary sheet music, possibly multi-part, optionally with
  **several photos of the same page**.
- **Output:** MusicXML + LilyPond (+ PDF) and a **double-check list** that gives a risk and a reason
  for every doubtful place.
- **Compute:** homr, Audiveris, gamera-omr, the E11 checker and LilyPond run on **music-farm**.

Decisions already made: trusted users with token auth; REST API plus a simple web UI (upload,
progress, download, review page). Standing rules: byte-identical output for identical input, every
decision carries a confidence or review flag, bounded local CPU use.

This revision folds in three things: a code review of rev 1 (with an independent second opinion), a
trial on your six example photos in `singakademie/lieder/photo/`, and your decision that the engines
themselves (homr, Audiveris, the E11 checker, the Tesseract setup) may be improved where that serves
the goals. The rule that follows from it: **fix a problem in the engine that has the information,
and keep a workaround in the pipeline only where no engine can know better.**

## Trial on the six example photos
Everything ran locally into the session's scratch folder; nothing in the repositories changed.

**Ännchen von Tharau, compared note by note with `singakademie/lieder/aennchen.ly`:**
| What | Result |
|---|---|
| homr alone, whole photo, 12 s | 239 of 241 notes exactly right (pitch, position in the bar, duration); key, 3/4, clefs, 24 bars, 4 systems all right |
| The two differences | Bar 5, tenor: homr adds a phantom A3 where tenor and bass share one notehead. Bar 18: tenor and bass share one printed notehead, and the `.ly` has it once per voice; splitting the staff into voices fixes this one. So **1 wrong note in 241**. |
| Could homr have known? | Yes. Its own notehead detection found one head at that spot, and it placed both the F3 and the A3 on it (same pixel position, although an A3 sits a line higher). That evidence is computed in `position_snap.py` and then thrown away. |
| sheetscan's `pipeline.py` on the same photo | Note F1 0.50: its octave-clef detector wrongly marks the treble clef as "8 below", so the whole upper staff is an octave low. |
| MusicXML → `musicxml2ly` → LilyPond | Runs, and the four voice variables match your `.ly` note for note. But the engraved upper staff gets a **bass clef** (both clefs of the two-staff part are applied to every voice), bar 12 gets a phantom double barline, and the part is called "Piano". |
| Lyrics (Tesseract, German, on the bands between the staves, crude crop) | 97 % of the letters of all four verses right. Many word spaces are lost and syllables are not yet assigned to notes. |
| Audiveris | Not run: the local build needs Java 25 and this machine has 21. The farm has it. |
| Not on the page | The dynamics and the header data in your `.ly` come from the Mutopia source, not from this print. |

**The other five photos (no transcription to compare with; bar counts checked by eye):**
- Three voice-and-piano pages (Vaccai): read as a voice part plus a two-staff piano part; bar counts
  (16, 17, 17), keys and time signatures right.
- The page of single-line exercises: 36 bars right, but its two separate pieces come out as one.
- "All mein Gedanken": **structure misread.** Its first system has three staves and the others two;
  homr read the three staves one after another, giving 22 bars instead of 13.

**What this means for the design:**
1. The notes are nearly right from one reader. The work that decides how close the result gets to
   your `.ly` is everything around the notes: layout, voices, lyrics, title, and the conversion to
   LilyPond.
2. Lyrics move into v1. All six examples have them, two in two languages.
3. Plain homr is the primary reading, not sheetscan's wrapper as it stands. Each of the wrapper's
   additions is taken over as a separate, checked decision.
4. Clef decisions and system layout need cross-checks and flags; both went wrong once in six pages.
5. Most of what went wrong is best fixed at the source: the system grouping and the discarded
   notehead evidence in homr, the two-voice blind spot in E11, the word spacing in the text reading.

## What the code review found (rev 1 → rev 2)
1. **The BWV vote is monophonic and configured by hand.** `norm.py` reduces chords to one note and
   forces clef and key from `movements.json`; `merge.py` needs the bar count, the bar length and
   hard-coded edition names; `build.py` writes choir parts for BWV 248 only.
2. **gamera-omr cannot read an unknown piece.** It takes clef, key and time from the BWV tables,
   reads only stack images of one staff, and its glyph models were trained on BWV 248 prints (note F1
   0.2–0.5 on unseen prints). It becomes an optional, gated third opinion.
3. **Audiveris and gamera-omr need flat pages; homr does not.**
4. **Two photos read by the same engine are not independent evidence.** On the two BGA scans homr was
   wrong in both in 319 bars where 27 would be expected by chance (`work/corpus/bga2_vs_bga.md`).
   A second engine helps far more: bars where two engines agreed were wrong 0 times in 2,722
   (`orch_consensus.py`). `bench/grouping/` has the full comparison.
5. **The E11 checker has limits that matter here.** Its risk numbers are calibrated on BWV 248 only.
   It reports bars with chords or two voices on a staff as clean without checking their pitches
   (`e11_homr_check.py:1269,1310-1316`), and it assumes one clef per voice for a whole run. Your
   choir pages have two voices on every staff.
6. Smaller fixes: per-job resume instead of a global cache; a fixed `SOURCE_DATE_EPOCH`; no host
   names in the result; uploads as raw `PUT` (Python 3.13 has no `cgi` module); review verdicts
   stored on the server; licensing, upload safety and retention were missing.

## Scope of v1
- **Read and cross-checked:** notes, chords, rests, ties, accidentals, clef, key and time, on single
  staves and grand staves, for any number of parts; choir scores with two voices per staff.
- **Read and flagged, not cross-checked:** lyrics (several verses and languages), title and part
  names, slurs, dynamics, articulations, repeats, voltas and barline types.
- **Not read in v1:** chord symbols, tablature, percussion, handwriting. The result says so.

## Terms
- **Take:** one photo or scan of a page. A page has one or more takes.
- **Carrier:** homr's whole-page reading of a page's best take. The final MusicXML starts as the
  carrier and is patched bar by bar.
- **Bar address:** `(page, system, staff, bar-in-system)`. Every reading of every engine and take is
  mapped to bar addresses by position on the page, so readings are compared at the same place.
- **Gate:** a measured threshold a reading or a milestone must pass before it is used.

## Architecture
```
browser / CLI ──HTTP──► omrsvc  (stdlib ThreadingHTTPServer + SQLite; no numpy, no cv2)
                          │  one orchestrator thread: runs each job's stages in order
                          │  each stage = one `music-farm map --report` subprocess in the job dir
                          ▼
                       music-farm ──► bmw1 / bmw3 (CPU)
                          engines: homr, audiveris, e11-check, tesseract, gamera-omr,
                                   pdftoppm, musicxml2ly, lilypond, omrpipe
```
Three layers, in a new git repo `~/git/music/omr-service/`:
- **`omrsvc/`, the service.** HTTP API, static UI, job queue, SQLite state. Stdlib only.
- **`omrpipe/`, the pipeline package.** A CLI with one subcommand per light stage. It is deployed as
  a farm engine and can also run in music-farm's local slots, so one runner covers farm and local
  work. It runs by hand without the service, which is how the bench uses it.
- **Engines**, improved at the source as listed under "Engine improvements".

Why a subprocess per stage instead of importing `music_farm.client`: the multi-server health, retry
and drift handling lives in closures inside `cmd_map` (`client.py:1276-1555`) and uses process-wide
state, and `creates=` already gives skip and resume. Cancelling sends SIGINT to the subprocess, which
cancels its farm jobs. After a service restart the stage is started again and skips what exists.

## Pipeline
| # | Stage | Engine | What it does |
|---|---|---|---|
| 1 | ingest | `omrpipe` (PDF: `pdftoppm`) | Check type and size, apply EXIF rotation, re-encode to PNG (drops metadata), hash. PDFs are only opened on the farm. |
| 2 | read-page | `homr` | Whole page, every take: MusicXML, plus a layout file (systems, staves, bar boundaries, a position and a self-check result per note) and a mask of the music ink. |
| 3 | layout | `omrpipe` | Build `score.json` from homr's layout file: systems, parts, pieces on the page, bar counts per system; image quality per take. |
| 4 | text | `tesseract` (new engine), `omrpipe` | Read the text bands between and around the staves with the music ink masked out: lyric lines per verse, title lines, part labels. Assign syllables to notes. |
| 5 | read-2nd | `audiveris` | Whole flat pages: MusicXML with lyrics, plus a layout file with bar boundaries and per-symbol grades. Photos are tried as they are; flattening them is milestone 6. |
| 6 | address | `omrpipe` | Map every reading to bar addresses using the layout files; vote clef, key and time per staff; settle the bar count per system (mode over staves, engines and takes, as in `orch_repair.py`). |
| 7 | check | `e11-check --manifest` (new mode) | The UNet detector re-examines each bar of each homr reading on the page image, with the clef and key in force at that bar, including bars with chords and two voices. |
| 8 | re-read | `homr` | Only for systems with a bar-count mismatch or disputed bars: the strip is cut out and read alone (the `orch_repair.py` idea). |
| 9 | vote | `omrpipe` | Choose the reading of every bar and compute its risk (next section). |
| 10 | assemble | `omrpipe`, `musicxml2ly`, `lilypond` | Patch the carrier, shape the parts, add lyrics and header, validate against the MusicXML schema, convert, engrave. |
| 11 | review | `omrpipe`, `lilypond` | `review.json`, scan crops, renderings of the chosen reading and the alternatives. |

Notes on the stages that the trial showed to matter:
- **`score.json`** is the per-job counterpart of `movements.json`/`orchestra.json`. Everything the BWV
  pipeline was told by hand is inferred here, each field with a confidence, and the user can override
  any of it (part names, staves per part, clef, key, time, which staves form a system, where a new
  piece starts). An override reruns only the stages after it.
- **Layout.** Staves joined by a system line at the left sound together. That rule goes into homr
  itself (improvement H2). The layout stage still checks the result: a system whose staff count
  differs from its neighbours, as in "All mein Gedanken", is flagged, and the bar counts of its
  staves must agree.
- **Clefs.** Octave-clef detection moves from sheetscan's wrapper into homr with a confidence (H4).
  An octave clef is accepted only if the part's pitch range or a second reading supports it;
  otherwise both possibilities are listed.
- **Lyrics.** Text bands come from the staff positions; music ink that reaches into a band (stems,
  ledger lines) is masked with homr's own mask, since that is what garbled lines in the trial.
  Syllables are assigned to notes by horizontal position, printed hyphens and hyphenation rules; a
  line whose syllable count does not fit its notes is flagged. Where Audiveris also reads the lyrics,
  the two readings are compared and differences are listed. The language is a job option.
- **Shaping.** A two-staff choir score becomes four voices (homr already separates two voices per
  staff; a notehead shared by both voices is written into both). Part names come from the printed
  labels or from a hint.
- **No bars vanish silently.** A system that cannot be resolved is kept from the carrier as
  `unverified` and always appears in the review list with its place on the page.

## Vote and risk
- **What is compared.** Per staff and bar, the set of `(onset, pitch, duration)` of all its notes,
  ignoring how an engine split them into voices (the measure `sheetscan/bench/evalscore.py` uses).
- **How the winner is chosen.** Among whole-bar readings only; a bar is never stitched together from
  pieces of different readings. The one recorded attempt at a constructed bar fixed 1 bar and broke
  11 (`merge.py:81-85`).
- **Grouping with takes.** The engine is the voting unit: each engine first settles its own reading
  of a bar across its takes, then the engines vote. This is not what `merge.tally` does (with the
  same number of takes per engine that is a flat vote), so the vote is written anew. Measured in
  `bench/grouping/`: when homr is wrong on one take it is wrong on the other in 65–86 % of the cases
  and gives the same wrong bar in half or more of them.
  - Where an engine's takes disagree, the take that another engine agrees with is that engine's
    reading; only then take quality and take number decide. On the BWV readings this removed 58 of
    226 wrong winners compared with "first take wins".
  - Ties between engines go to homr, then Audiveris, then gamera-omr. With two engines the second
    one therefore never overrules homr; its work is to break ties between homr's takes and to flag.
  - A homr reading that E11 flags with a recommended kind is dropped if another reading remains.
  - Audiveris and gamera-omr readings of a part only vote and flag if they agree with the result in
    at least 80 % of its bars (the gate in `merge_mvt.py`). A weak second engine flags a fifth to a
    third of the correct bars, which makes the list useless. A gated-out engine is reported.
- **Risk of a bar** (probability the chosen reading is wrong):
  - Start from E11's `bar_risk()` for the supporting homr reading; over several takes use the median.
  - Raise it where homr's self-check fires (a note without a notehead of its own, a pitch that does
    not match its notehead's height, a low decoder probability) or where Audiveris gave a low grade.
  - Agreement of a second engine lowers the risk, agreement of a second take of the same engine
    does not. The factor is fitted on the bench, not assumed: engines fail in the same bars more
    often than chance (129 against 31 expected on the BWV readings), though rarely the same way.
  - If engines disagree, the risk is at least the disagreement rate.
  - A bar E11 could not really check (chords, two voices, no supporting reading) is `unverified`
    unless a second engine agrees, and `unverified` bars are always listed.
- **Calibration.** The constants start from the BWV values and are marked `calibration: "bwv248"`.
  Until they are refitted on real photos they are used for ordering the list, not as probabilities.
- **Cross-part check.** `review_map.shift_suspects` (a part that fits the others better one bar off)
  is reused with the top line of each staff as input.

## Output (deterministic zip from `GET /v1/jobs/<id>/result.zip`)
- `score.musicxml`: the carrier with patched bars, shaped parts, lyrics and header.
- `score.ly`, `score.pdf`. The two-staff clef problem seen in the trial came from homr writing two
  `<attributes>` elements in the first bar; homr now writes one (H4), and the clefs come out right.
- `review.json`: items sorted by risk, plus a summary. One item:
  ```json
  {"id": "r0007", "kind": "bar", "part": "P2", "part_name": "Tenor", "bar": 5,
   "page": 1, "take": 1, "bbox": [2150, 1090, 2370, 1310], "risk": 0.31,
   "reasons": [{"code": "vote.engines_disagree"}, {"code": "e11.phantom_note"}],
   "winner": "F3/1 A3/1 C4/1", "alternatives": [{"source": "audiveris", "reading": "..."}],
   "crop": "review/r0007.png", "render": "review/r0007-ly.png"}
  ```
  - Item kinds: `bar`, `lyric_line`, `text`, `system`, `part`, `page`.
  - Reason codes are namespaced: `e11.*`, `vote.*` (`engines_disagree`, `takes_disagree`,
    `single_reading`, `unverified`, `bad_length`), `layout.*` (`system_unresolved`,
    `staff_count_changes`, `barcount_mismatch`, `new_piece`), `attr.*` (`clef_uncertain`,
    `key_uncertain`, `time_uncertain`, `barline_unusual`), `lyrics.*` (`syllable_count`,
    `low_ocr_confidence`), `image.*` (`blur`, `low_resolution`, `clipped`), `engine.*` (`failed`,
    `gated_out`), `asm.*` (`bar_replaced`, `padded`), `check.shift_suspect`.
  - Positions come from homr's layout file and, for E11 reasons, from `flags.json` (after E3).
  - The summary gives bars read, bars to double-check, systems not read, what was passed through
    unchecked, what was not read at all, and which calibration applies.
- `review/*.png`: the scan crop (both takes side by side when they disagree) next to the rendering.
- `provenance.json`: input hashes, engine version hashes, pipeline version. No timestamps and no
  host names; those are in the job status only.

## Service
**API** (bearer token per user; the browser UI gets an HttpOnly, SameSite=Strict cookie):
| Method | Path | Purpose |
|---|---|---|
| POST | `/v1/jobs` | create a job with options (language, part hint) → `{id}` |
| PUT | `/v1/jobs/<id>/pages/<p>/takes/<t>` | upload one image as the raw request body |
| PUT | `/v1/jobs/<id>/pdf` | upload a PDF; its pages become pages with one take each |
| PUT | `/v1/jobs/<id>/score` | hints and overrides for `score.json` |
| POST | `/v1/jobs/<id>/start` | start, or rerun after new takes or overrides (only stale stages run) |
| GET | `/v1/jobs/<id>?wait=S` | state, per-stage and per-page progress (long-poll, as in music-farm) |
| GET | `/v1/jobs/<id>/layout` | `score.json` and the overlay images |
| GET | `/v1/jobs/<id>/result.zip`, `/score.musicxml`, `/score.ly`, `/score.pdf`, `/review.json`, `/review/<rid>.png` | outputs |
| POST | `/v1/jobs/<id>/review/<rid>` | store a verdict (`ok`, `wrong`, note) |
| GET / DELETE | `/v1/jobs`, `/v1/jobs/<id>` | list own jobs; cancel and purge |
| GET | `/v1/health`, `/v1/info` | including farm reachability and engine versions |

**Web UI** (static HTML and JS served by the service, no build step):
1. **Upload:** drop photos or a PDF; photos of the same page go on one card.
2. **Progress:** pages × stages grid, and per page the detected systems and parts drawn on the photo,
   with a form to correct them.
3. **Result:** downloads and the summary sentence.
4. **Review:** the list sorted by risk, filterable by part and page; scan crop next to the rendering;
   verdict buttons. Where the flagged bars of a page cluster in a blurred region it suggests adding
   another take of that page.

**State and storage**
- SQLite holds jobs, stages (state, attempt, error) and review verdicts.
- Each job is one directory with fixed relative paths. It is the farm's working directory, so paths
  in outputs are relative.
- Jobs are purged after a configurable number of days. Uploads are refused when the disk quota or
  the per-job limits (file size, page count, pixel count) are exceeded.
- At most N jobs run at once (default 2); the rest queue.
- The service host is an ordinary music-farm client: it needs `client.conf` and the engine checkouts,
  because music-farm only uses servers whose deployed engine equals the local checkout. Deploying
  engines stays a manual `music-farm deploy`.

**Determinism**
- `SOURCE_DATE_EPOCH` is one constant from the service configuration; `LANG=C.UTF-8`, `TZ=UTC`.
- homr runs on CPU only and `--allow-stale` is never used, since GPU output and mixed engine versions
  are not byte-identical.
- Review ids are counters in (part, bar) order; JSON keys are sorted; risks are rounded to four
  places; zip entries have fixed order, times and modes.
- If an engine version changes during a job (music-farm's drift error), the affected stage is wiped
  and rerun so one job never mixes versions.

**Upload safety and privacy**
- File types are decided by content, not by name. Images are decoded once, on the farm, with a pixel
  limit, and re-encoded; that also removes EXIF data such as GPS position and gives every engine the
  same orientation.
- The service binds to localhost by default; TLS comes from a reverse proxy or a certificate option
  as in music-farm.

**Licensing.** homr, Audiveris and sheetscan are AGPL-3.0, and the service runs patched homr and
Audiveris for users over a network. The service should therefore be AGPL-3.0-or-later and link to its
own source and to both patched engines. music-farm (GPL-2.0-or-later) is only called as a program.
homr's weights were trained partly on non-commercial data, which fits private use only.

## Engine improvements
Each item names the goal it serves and the milestone (M) it belongs to. Every engine change is
measured on the bench before and after, must leave the BWV 248 outputs unchanged or explain each
difference, and must still give byte-identical reruns. Changes go on small branches that can be
offered upstream.

**homr** (`~/git/music/homr`, local branch)
| # | Change | Why |
|---|---|---|
| H1 | Write a layout file next to the MusicXML: systems, staves with their line positions, the barlines homr detects, and the sections of the page. **Done** (`--write-layout`, `<name>.layout.json`). The barline list is raw segmentation output with false entries (stems, clef strokes), so it bounds a bar's box but cannot count the bars of a system. Whole-bar rests still have no position. | Bar addressing becomes a lookup instead of an inference. M2 |
| H2 | Group staves into systems by the system line that joins them, also when the staff count changes between systems. **Done.** A page whose systems do not fit one set of parts is read in sections, one MusicXML file each; the assemble stage joins them (outer staffs stay the outer parts, flagged, and the job option `joins` overrides the guess). "All mein Gedanken" has its 13 bars; a five-staff score page went from 41 to 123 of 213 notes in place. Open: a clef change in the middle of a two-staff system is placed late. | Fixes the "All mein Gedanken" misreading at its source. M2 |
| H3 | Keep the self-check evidence: per note, whether it got a notehead of its own, whether its pitch matches that head's height, and the decoder's probability. **Done** (a `check:` comment next to `imgpos`). On Ännchen the one wrong note is the only one with all three signs; 8 of 47 right staff-bars carry a single sign. The review list orders by the number of signs on one note; these are not probabilities. | A risk signal that also works where E11 cannot check. M2 |
| H4 | Move sheetscan's additions into homr proper. **Done:** schema-valid element order with one `<attributes>` element per place; `--octave-clefs` (every clef says on how many lines of its part the 8 was seen; an octave clef needs at least half of them; Ännchen's false 8 was two specks in the bracket line and is gone; the two full-score pages went from 123 to 157 of 213 and from 135 to 178 of 231 notes; about 7 printed 8s with broken loops in a survey of 545 clefs are missed); `--repair-tuplets` (changed notes are marked; no scan or photo of the bench prints a tuplet, one engraved test page gained a bar). Part names are not homr's to know; the assemble stage sets them. | One reader for the service and for sheetscan; no monkey-patching. M1 |
| H5 | Export the music-ink mask of the page (**done**, `<name>.ink.png` with `--write-layout`: staff lines, heads, stems, barlines, clefs, braces; not beams, flags, rests or slurs), and the dewarped staff strips at full resolution (not done: levelling the staffs did not make photos readable for Audiveris, see milestone 6). The text stage does not use the mask by default: on Ännchen it gains nothing (794 of 803 letters with it, 796 without). | Clean text bands for the lyric reading (M3); flat input for Audiveris and gamera-omr on photos (M6). |
| H6 | Report barline types with a confidence. **Done** (`--output-barline-checks`): the phantom double barline of Ännchen has 0.48, the printed ones of the bench 0.63 to 0.86. The service lists one below 0.55 with a risk; four barlines are thin ground for that number. | The phantom double barline in Ännchen bar 12. M2 |
| H7 | Try upstream's newer model on the bench before rebasing the local branch. **Done: not adopted.** Upstream (104 commits ahead, model 617) reads the six photos worse: Ännchen 177 of 241 voice-line notes (durations doubled in two-voice chords), the three-staff system still not read, extra bars on a Vaccai page. It does fix the phantom note in Ännchen bar 5. Try again when upstream changes. | Adopt only if the bench improves. M0 |

**E11 checker** (`partitur/BWV248/gemeinfrei/scripts/e11_homr_check.py`, farm engine `e11-check`)
| # | Change | Why |
|---|---|---|
| E1 | `--manifest FILE --out FILE`: a generic mode for page images and bars with note positions, with clef and key per bar. **Done**, in partitur master since 2 Dec 2026 (merged from branch `omr-service`); the BWV mode gives the same 15 files for movement 12 before and after. The service runs it as the optional stage `check`. | Runs on any score, and across clef changes. M2 |
| E2 | Check bars with chords and two voices per staff. **Partly done:** every note is paired with its own head, so pitch, missing and extra notes are checked there too; rhythm and ties are not, and each bar says what was not checked. On Ännchen the detector finds the phantom note and disagrees in 3 of the 47 right staff-bars. Its two models disagree on most heads of that photo (148 of 235 low-confidence), so E4 matters. | Your choir and piano pages consist of such bars. M2 |
| E3 | Write the position of every finding and reason. **Done** for the manifest mode; the BWV `flags.json` is unchanged. | The review list can point at the notehead, not just the bar. M2 |
| E4 | Measure the detector on the real photos; if it is weaker there, add photo-like variants to the training set while keeping the set at about 80k crops by trimming older samples. | Photos are the service's main input. M2–M6 |
| E5 | Refit the risk constants on the generic bench and replace the per-edition priors by priors per kind of source (clean print, old print, photo). **Prepared, not done:** the bench records how often a bar with each risk level and each reason is wrong ("What the signs are worth"), and the service stores the users' verdicts per reason (`GET /v1/verdicts`). The numbers on the list are still an order. | Risks that mean something outside BWV 248. M4 onwards |

**Audiveris** (`~/git/music/audiveris`, local branch)
| # | Change | Why |
|---|---|---|
| A1 | On export, write a deterministic layout file: bar boundaries per system and staff, and bounds and grade per note. **A1 to A4 are not done:** the service lays Audiveris's bars beside homr's by the page's structure (systems, staffs, bars in order), which needs no layout file, and tells a failed run by the missing export. They become worth doing when Audiveris is to replace bars or to give a second lyric reading. | Bar addressing and a second uncertainty signal without unpacking the `.omr` project, whose bytes are not stable yet. M4 |
| A2 | Exit with an error when a sheet is rejected or nothing is exported; commit the pending fix in `Voices.java`. | The pipeline no longer has to read the log to see a failure. M4 |
| A3 | Make the settings a photo needs reachable in batch mode: language, the "poor quality" profile, an interline hint. | Fewer rejected photos. M4 |
| A4 | Use the lyrics Audiveris already attaches to notes as a second lyric reading. | Lyrics become cross-checked instead of only flagged. M4 |

**Tesseract** (distribution package; the work is in how it is driven and in its models)
| # | Change | Why |
|---|---|---|
| T1 | A farm engine that reads one text line at a time and returns word boxes; the better (`tessdata_best`) models; Italian, French, Latin and a Fraktur model for titles besides German and English. **Partly done:** the stage `text` reads straightened strips with word boxes, locally, with the installed models (German and English here); the job option `language` takes any installed Tesseract language. | Line reading with boxes is what syllable assignment needs. M3 |
| T2 | Music-aware splitting in `omrpipe`: word spaces from the gaps between boxes, syllable cells from the note positions above the line. **Done:** word spaces from the gaps inside a word relative to the line's letter gaps, capitals and the reader's word list; syllables by groups of vowels, one per note where the counts match, else by position with the line listed. Ännchen: words 62 % to 88 %, 223 of 240 syllables on their note. | The trial lost many word spaces ("diemir", "sieistmein"). M3 |
| T3 | If the bench shows a need: fine-tune a model on lyric lines rendered by the existing synthetic corpus (`synth_corpus.py` already sets lyrics). | Hyphens, extender lines and verse numbers are unusual for a general text model. After M3 |

**Others**
- **LilyPond:** `musicxml2ly` 2.24 gives every voice of a two-staff part the lower staff's clef when
  the first bar has two `<attributes>` elements, which is valid MusicXML. The service no longer
  depends on it (H4), so a fix in `~/git/music/lilypond` is optional. The farm's `musicxml2ly`
  engine is the distribution package and would not pick up such a fix by itself.
- **music-farm:** new engine configs `tesseract` and `omrpipe`; a SIGTERM handler for `map` (SIGINT
  works today). The homr branch of this project runs on the farm as its own engine `homr-svc`
  (`dist/farm/homr-svc.conf`), so the plain `homr` engine stays as it is. Read on the farm and
  read here, Ännchen differs in one note position by one pixel (the notes are the same), so a
  result is byte-stable per host, not across hosts.
- **gamera-omr (M6, optional):** `read --clef --key --time` instead of the table lookups.

Code taken over into `omrpipe` and generalised there, leaving the BWV scripts untouched: the bar
key, alignment and vote from `merge.py`; strip cutting and `fill_missing` from `orch_stack.py`; the
bar-count repair from `orch_repair.py`; the crops from `barimg.py`/`orch_review.py`; the polyphonic
bar format and its text notation from `piano_read.py`/`piano_apply.py`.

## Milestones
Each milestone ends with a measured result on the bench.

0. **Bench first.**
   - The six photos in `singakademie/lieder/photo/`, with `aennchen.ly` as the first truth; the
     comparison script from the trial becomes the first bench tool.
   - BWV 248 pages from `work/` (regression), pages from the E11b synthetic corpus, and the same
     pages through `sheetscan/bench/degrade.py`.
   - A grouping test on existing BWV readings (bga/bga2 as takes, homr/Audiveris as engines) to
     confirm the vote grouping before any new code.
   - Metrics: note F1, share of wrong bars that are flagged, share of flagged bars that are wrong,
     lyric letters right, seconds per page.
   - Engine work: H7 (is upstream homr better on this bench?).
1. **Skeleton.** Service, job directory, farm stages, homr with H4, choir shaping,
   MusicXML/LilyPond/PDF out, upload and progress pages. *Gate:* Ännchen engraves with the right
   clefs and at least 240 of 241 notes; every bar is listed as `unverified`.
2. **Layout and checker.** Engine work H1, H2, H3, H6 and E1, E2, E3. Then `score.json`, bar
   addresses, review list with crops, review page. *Gate:* the phantom note in Ännchen bar 5 is on
   the list; "All mein Gedanken" comes out with 13 bars; the exercises page is split into two pieces
   or flagged.
3. **Lyrics and header.** Engine work H5 (ink mask), T1, T2. Text bands, verses, syllable assignment,
   title and part names. *Gate:* at least 97 % of Ännchen's lyric letters with word spaces restored,
   and every line that does not fit its notes is flagged.
4. **Second engine and vote.** Engine work A1–A4 and E5. Audiveris readings, the vote, the patched
   carrier, lyrics compared between the two readers. *Gate:* note F1 not below homr alone; more wrong
   bars flagged than in milestone 2.
5. **Takes.** Several takes per page, retake suggestions, adding a take to a finished job. *Gate:*
   two takes score at least as well as the better one alone.
6. **Photos for the other engines.** If Audiveris fails the 80 % gate on photos as they are, read
   homr's dewarped strips (H5) instead; E4 if the detector is weak on photos; gamera-omr after its
   patch. *Gate:* a higher share of verified bars on photo pages; otherwise photos stay homr + E11.
7. **Polish.** A LilyPond writer in the style of your hand-made files (one variable per voice,
   `\relative`, `\lyricmode` blocks, header), text corrections of a bar in the `piano_apply.py`
   notation, a Verovio score view with flagged bars highlighted (pieces of `sheetscan/web`), RPM and
   systemd unit, refitting the risk constants on stored verdicts.

**Where the milestones stand** is kept in [README.md](README.md), section "Status", with
the numbers of the bench. In short: 0 to 5 are done (the second reader as a check that
confirms or questions, not as a vote that replaces bars), 6 was tried and not adopted
(levelling the staff lines does not make a photo readable for Audiveris), 7 is done
except the score view in the browser and the refit of the risk numbers.

## Verification
- **Determinism:** run the same job twice (a minute apart, different directories, once on the farm
  and once in local slots) and `cmp` the two result zips.
- **Accuracy and review quality:** the bench of milestone 0 after every milestone, numbers kept in
  the repo so regressions show.
- **Engine changes:** for each one, the bench before and after, two runs compared with `cmp`, and the
  BWV 248 outputs compared with their current checksums (as `work/xml_before.md5` does today).
- **No silent loss:** "All mein Gedanken" (changing staff count), the exercises page (two pieces) and
  a job with one engine failing must each produce review items and a complete score.
- **Robustness:** kill the service mid-job and restart it (the job resumes); stop one farm server
  (tasks move); cancel a job (farm jobs are deleted); upload an oversized image and a non-image
  (both refused).
- **Load:** two jobs running must keep the local load below twice the core count.
- **Tests:** unit tests for bar addressing, the vote, syllable assignment and the `review.json`
  schema; an end-to-end test against a local music-farm server, in the style of
  `music-farm/tests/test_farm.py`.

## Main risks
- **Bar addressing** carries everything after it. With homr's and Audiveris's layout files (H1, A1)
  it is a lookup; without them it would have to be inferred from note positions, and homr gives none
  for whole-bar rests.
- **The checker is weakest on your material.** Until E2 lands, homr's self-check (H3) and the second
  engine are the only cross-checks on choir pages, and Audiveris on photos is unproven.
- **Engine patches can drift from upstream.** They stay small, each on its own branch and offered
  upstream; the homr branch already carries one such patch.
- **Risk numbers outside BWV 248** are unproven until the bench has real photos with truth.
- **Syllable assignment** is new; the print often omits hyphens between closely set syllables.
