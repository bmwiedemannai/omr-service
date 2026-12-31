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
| `omrpipe/` | The pipeline package: one command per stage or tool. Needs Pillow and numpy, and the `tesseract` command for the text stage. |
| `bin/` | `omr-service` and `omrpipe`, started from this checkout. |
| `dist/` | `omr-service.conf.example` (the configuration, with comments), the systemd user unit, the farm engine config for homr. |
| `Makefile`, `omr-service.spec`, `omr-service.changes`, `_service` | `make install`, `make check`, `make verovio`, `make obs`; the RPM package, built in OBS (installs under `/usr/lib/omr-service`; section "Installing"). |
| `bench/` | Test cases with known facts, the runner, and the recorded results. |
| `tests/` | Unit tests and an end-to-end test of the service with stand-in engines; `tests/ui/walk.mjs` drives the web UI in headless Chromium against a running instance. |

The engines live next to this repository: `../homr`, `../audiveris`,
`../partitur/BWV248/gemeinfrei/scripts/e11_homr_check.py`. homr's changes for this
project are on its branch `ours`, checked out in `../homr-ours` and published at
https://github.com/bmwiedemannai/homr (AGPL-3.0). The package pins one commit of it
(`_service`, `homr_rev` in the spec) and carries that source as `homr-REV.tar.xz`
beside the service's own; a running service names the commit as its homr version, and
the page's "Source" link (`source_url`) should lead to where both are, for omr.zq1.de
the OBS package. Whatever homr commit is put on a public instance is pushed to that
branch first.

## Installing

There are three ways, from most to least self-contained. In the first two the reader
homr comes with the package as source (this project's branch), and `omr-service-setup`
fetches its Python packages and models once, in the versions the bench was measured
with (`dist/homr-requirements.txt`; about 400 MB from PyPI and GitHub). Tesseract,
LilyPond and poppler come from the distribution. Audiveris (the optional second reader)
and the notehead detector (the optional checker) are in neither: they are added as
`[engine ...]` sections that point to an installation of them.

**A container** (`dist/container/`):

```sh
podman run -d --name omr-service -p 127.0.0.1:8770:8770 -v omr-service:/var/lib/omr-service \
    registry.opensuse.org/home/bmwiedemannai/music/containerfile/omr-service
podman logs omr-service                              # the token of the first user
podman exec omr-service omr-service --new-token anna # a further user
```

Jobs, users and (unless they are in the image) homr's packages and models live in the
volume. `-e OMR_SERVICE_TOKEN=...` chooses the first user's token. An image that needs
no network when it runs is built here from an RPM (one from `osc build`, see the
package below): `dist/container/build-local.sh omr-service-*.noarch.rpm`.

**A package** (`omr-service.spec`, built in the OBS project
[home:bmwiedemannai:music](https://build.opensuse.org/package/show/home:bmwiedemannai:music/omr-service)):

```sh
zypper install omr-service lilypond poppler-tools tesseract-ocr tesseract-ocr-traineddata-german
systemctl enable --now omr-service        # the first start sets homr up: a few minutes
sudo -u omr-service omr-service --new-token anna
```

It runs as the user `omr-service`, listens on 127.0.0.1:8770, keeps everything below
`/var/lib/omr-service` and is set up in `/etc/omr-service/omr-service.conf`. To reach
it from other hosts, set `bind = 0.0.0.0` there (in a trusted network; otherwise put a
reverse proxy with TLS in front) and open the port:
`firewall-cmd --permanent --add-service=omr-service && firewall-cmd --reload`.

The package's `_service` fetches its sources: this repository and homr's branch
`omr-service` from GitHub, each at a pinned commit, and the Verovio npm package, whose
toolkit file the spec checks against the hash of `make verovio`. It runs by hand
(`mode="manual"`) and the fetched files are committed with the package, so OBS builds
from files that can be looked at, and the same commits give the same files. To update
the package: set the commits in `_service` (homr's also as `homr_rev` in the spec), add
an entry to `omr-service.changes`, then `make obs`: it checks that spec and `_service`
agree and copies spec, `_service` and changes into a checkout of the OBS project. There:
`umask 022; osc service manualrun` (needs obs-service-tar_scm, -recompress,
-set_version and -download_url), carry the Version line it wrote
(`0.1.0+git<date>.<commit>`) back into the spec here, delete the tarballs it replaced,
`osc ar`, `osc build` to try it, `osc commit`.

**From a checkout**, for one person with their own engine checkouts or a music-farm:
the next section. `make verovio` fetches the toolkit of the score view (it is not in
git); without it everything but that view works.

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
`DATA/jobs/<id>/` (layout at the top of `omrsvc/jobs.py`). The same can be done in the
browser at `/`.

What a job does, stage by stage:

| Stage | Engine | What |
|---|---|---|
| `pdf`, `ingest` | pdftoppm, omrpipe | PDF pages to images; every image upright, re-encoded, with a small preview. |
| `read` | homr | Every take of every page: MusicXML with homr's own signs of doubt, the layout file. |
| `text` | omrpipe + Tesseract | Lyric lines per verse, the title lines, the part names (option `language`, `none` to skip). |
| `second` | Audiveris (optional) | A second reading of the take that carries the page. |
| `assemble` | omrpipe | One score from the pages: parts, voices, lyrics on their notes, pieces; takes and the second reader held against it. |
| `check` | E11 checker (optional) | The notehead detector compares every bar with the page image. |
| `engrave` | musicxml2ly, LilyPond | `score.ly`, `score.pdf`, `voices.pdf`. |
| `review` | omrpipe | `review.json` with crops of the page, `provenance.json`, `result.zip`. |

Job options (`POST /v1/jobs` or `PUT .../options`, then `POST .../start` to run again;
only the stages after the change run):

| Option | Meaning |
|---|---|
| `title`, `part_names` | Override what was read from the page. |
| `layout` | `asis`, or `choir`: two staffs with two voices each become four voices. |
| `language` | Tesseract language of the lyrics (`deu`, `eng`, `deu+eng`, ...), `none` for no text. |
| `joins` | `{"5": [0, 2]}`: from bar 5 the staffs of the page are parts 0 and 2 (where the staff count changes). |
| `split_pieces` | Write `piece-N.*` files where a page holds several pieces (default on). |
| `fixes` | `{"P2:5": "F3/1 A3/1 C4/1 | F3/1 F3/1 F3/1"}`: this bar of this part, written out by hand (`omrpipe/fix.py` has the notation). |
| `staves`, `page_bars` | `{"3": [[0, 1, null, 2]]}`, `{"3": [5]}`: page 3 has one system whose staffs top to bottom are parts 0 and 1, a staff that is no part, part 2; it has 5 bars. Written by `omrpipe work job` from a work manifest; a page whose staffs do not add up to this is not used and its bars are listed as not read. |

Several photos of one page are uploaded as takes 1, 2, ... of that page. The take the
reader doubts least carries the page; the others are held against it bar by bar.

The result: `score.musicxml`, `score.ly` and `score.pdf` (converted by musicxml2ly),
`voices.ly` and `voices.pdf` (the same score written the way one types it by hand: a
`\relative` variable per voice, a `\lyricmode` block per verse; left out where the
music needs tuplets or more than two voices on a staff), `review.json` (the list, most
doubtful first, each item with its reasons and a crop), `score.json` (what was inferred)
and `provenance.json` (inputs, engine versions, options). A verdict on a list item
(`POST .../review/<id>`) is stored with what the list said about it and outlives the
job; `GET /v1/verdicts` counts per reason how often it stood on an item found wrong.

Known limits:
- The numbers on the list are an order, not probabilities.
- Lyrics, title and part names are read once by one text reader and not cross-checked.
- The second reader confirms or questions bars; it never replaces one. On phone photos
  it agrees too rarely with homr to count (the result says so), also when the staff
  lines are levelled first.
- Full-score pages with many staffs are read much worse than songs and choir pages.
- The checker, the text stage and Audiveris run on the service host; homr, the PDF
  pages and the engraving can run on the farm.
- A PDF engraved on the farm differs from one engraved here if the hosts have different
  text fonts (LilyPond's first choice is C059, package `urw-base35-fonts-C059` with
  `-NimbusSans` and `-NimbusMonoPS`), and homr read on the farm can differ by a pixel in
  a note's place. Within one host two runs are byte-identical.
- If the service is killed with SIGKILL, a local engine process it started keeps
  running to its end; a normal stop (SIGTERM) ends it and queues the job again.
- The score view in the browser (Verovio draws `score.musicxml`, the listed bars are
  marked and linked with the list) needs the toolkit that `make verovio` fetches; the
  package and the container have it. It marks nothing if Verovio counts other bars or
  staffs than the MusicXML has, and says so. Parts with two staffs were not tried.

## Bench

```sh
HOMR_SRC=../homr-ours ../work/venv/bin/python -I bench/run.py          # all cases, homr alone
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
| [pipeline@d5333199c3](bench/results/pipeline@d5333199c3-homr@c6c0e7d367-e11@250308c61a-aud@2ada0dad54.md) | Everything the service does to one page (homr with all its options, text, Audiveris, assemble, the checker, review) on all 26 cases. Of 56 wrong staff-bars 53 carry a sign of doubt, and so do 78 of 370 right ones; of the 295 bars without a sign 3 are wrong. Its last section says how often a bar with each risk level and each reason is wrong. |
| [pipeline@12e81fd79f](bench/results/pipeline@12e81fd79f-homr@e87541662b-e11@250308c61a-aud@2ada0dad54.md) | The same with homr in fp32 on the CPU (`--gpu no`) and the risk model of 0ee8da2. Noteheads right as before in 23 of 26 cases; the synthetic duet page (two cases) loses 5 of 43, synth-piano-photo gains 3 of 90. Of 58 wrong staff-bars 45 have a risk of 0.1 or more, and so do 33 of 368 right ones (the fp16 run reviewed with the same model: 46 of 56 and 32 of 370). |
| [pipeline@38e620987d](bench/results/pipeline@38e620987d-homr@2ea28773f2-e11@250308c61a.md) | The state after milestone 2: homr with layout, assemble, the checker and review on 23 cases. |
| [homr@47a7dbf7df](bench/results/homr@47a7dbf7df.md) | The local homr branch on all 23 cases. Ännchen: 236 of 236 printed noteheads plus one phantom, 240 of 241 voice-line notes. |
| [homr@5949126502](bench/results/homr@5949126502.md) | The branch before the element-order change; same notes. |
| [homr@e719508810](bench/results/homr@e719508810.md) | Upstream homr with its newer model on the six photos: worse (Ännchen 177 of 241), so not adopted. |
| [lyrics-tesseract-5.5.4](bench/results/lyrics-tesseract-5.5.4.md) | Stock Tesseract on Ännchen's lyric bands: 96.8 % of the letters, 62.2 % of the words. |
| [grouping](bench/grouping/README.md) | Takes of one engine repeat their errors; the engine has to be the voting unit. |

Tools:

```sh
bin/omrpipe describe FILE.musicxml       # parts, bars, key, clefs, unusual barlines
bin/omrpipe compare TRUTH.ly FILE.musicxml --staves "SVar,AVar;TVar,BVar"
bin/omrpipe work propose WORK.json SOURCE MOVEMENT   # a whole work from a manifest
bin/omrpipe lynotes FILE.ly              # the notes of a LilyPond file bar by bar, by LilyPond
bin/omrpipe ingest IN OUT.png --turn auto            # a photo that lies on its side
```

`omrpipe work` runs a movement of a larger work (a full score of many pages, several
editions) through the same stages from a manifest that names the parts and, per
source, the staffs of every system: `pages`, `propose`, `job`, `bars`, `truth`,
`score` (`omrpipe/work.py` has the format). First use: Vivaldi's Gloria,
`../partitur/vivaldi/gloria-d/` (README there: movement 1, choir, two born-digital
editions as the truth, two scans scored against it).

A source can also be a pile of phone photos (`"files"` in place of `"file"`), a part
a staff that two voices share (`"voices": 2`), and the truth of a movement a
LilyPond file made by hand (`work lytruth`; `omrpipe/lynotes.py` lets LilyPond
itself say what the notes of the file are, so chords, tuplets, pickups and repeats
are covered). A truth file is generated and goes stale when its source is
corrected: `work lytruth` records the sha256 of the LilyPond file, `work score` and
`work rows` refuse a truth that no longer is what its source (or the settled file
next to it) says and write which truth file they used (`"truth"` in work-score.json,
work-rows.truth.json), and `work truthcheck WORK.json all [--truth DIR]` checks every
truth of a work, or a copy of its truth directory (`omrpipe/truthcheck.py`).
Systems of other pieces on the same photo are skipped (`"skip"`); a
system cut out of the middle of a reading keeps the clef, key, time and divisions
that were in force there. `omrpipe ingest --turn auto` turns a page upright by reading
its text in all four directions (a phone held flat over a book records "upright" for
a page on its side) and writes what it found next to the image (`.turn.json`); the
service does not use it yet.

## Tests

```sh
python3 -W error -m unittest discover -s tests
```

## Status

What each milestone of [DESIGN.md](DESIGN.md) came to. Numbers are from the bench.

- **0 Bench: done.** 23 one-take cases and 3 two-take cases; six real phone photos, one of
  them (Ännchen) with a hand-made truth. Open: seconds per page are printed, not
  recorded; there is no real phone photo with a second take.
- **1 Skeleton: done.** Ännchen: 240 of 241 voice-line notes, right clefs.
- **2 Layout and checker: done.** homr groups staffs into systems by the line that
  joins them and reads a page with changing staff counts in sections; every note
  carries homr's own signs of doubt, double barlines and octave clefs say how sure they
  are. The three gates hold: Ännchen's wrong bar is first on the list, "All mein
  Gedanken" has its 13 bars, the exercises page comes out as two pieces. The detected
  systems are drawn on the page in the browser, with a form to correct a guessed join.
  Open: the detector on photos (its two models disagree on most heads of a phone
  photo); rhythm checks on two-voice staffs; a clef change in the middle of a system is
  placed late.
- **3 Lyrics and header: done.** Ännchen: 99.1 % of the letters and 87.8 % of the words
  of four verses (stock Tesseract: 96.8 % and 62.2 %), 223 of 240 syllables on their
  note; every line that does not fit its notes is listed. Title and part names come
  from the page and are marked as read once (the title is read "Annden von Tharau").
  Open: only German and English models are installed here; no second text reading.
- **4 Second reader: done as a check, not as a vote.** Audiveris confirms or questions
  bars where it agrees with homr in 80 % of a part's bars. Of the 153 part-bars it
  confirmed on pages with a truth none is wrong, and where it sees more staffs in a
  system than homr, the parts homr did not read there are listed first. On flat pages it confirms most bars (40 of 40 on the clean
  chorale page); on phone photos it does not pass the gate. It never replaces a bar:
  the grouping test showed that takes of one reader repeat their errors, and with two
  readers there is no majority. Open: the Audiveris patches A1 to A4, a second reading
  of the lyrics, refitting the risk numbers (the bench and the stored verdicts now
  collect the data).
- **5 Takes: done.** Every take is read; the one homr doubts least carries the page and
  the others are held against it. A bar is taken from another take only on a majority
  of takes. Gate "at least as good as the better take": 36 of 43 (equal), 163 of 163
  (equal), 26 of 32 where the better take alone has 27: the take with fewer doubts was
  the one with one note more wrong. A page that is much in doubt suggests another
  photo.
- **6 Photos for the other readers: tried, not adopted.** With the staff lines levelled
  Audiveris agrees with homr in 54 and 58 % of the bars of Ännchen's two staffs (54 and
  63 % on the photo as it is) and still loses the barlines of the degraded chorale
  page. Photos stay with homr and the checker. gamera-omr was not taken up.
- **7 Polish: mostly done.** `voices.ly` in the style of a hand-made file (read back
  against `aennchen.ly`: every note of soprano, alto and bass, 59 of 60 of the tenor,
  all rests and spacers in the same places); a bar written out by hand replaces the
  reading; verdicts are stored; a score view in the browser with the listed bars
  marked; PDFs to look at or to save; a package, a system service and a container
  (section "Installing"). The risk numbers are fitted (below).
- **A songbook page with two songs (25 Dec 2026).** From job 3 of the running service, a
  phone photo of two four-part songs with upbeats, repeat signs and breath marks; checked
  against the settled truth of both songs (38 staff-bars): 36 right as read, 38 with the
  changes below.
  - The list says what the vote of the four further readers came to instead of "one
    reader only": `vote.readers_agree` (30 of the 38 bars here) or `vote.readers_open`,
    and why a reader has no word (its bars could not be laid on the reading's, it was
    unsure of its own reading, it could not tell the voices apart); `reader.no_bar` where
    the readers found fewer bars on the line than the reading.
  - A piece also ends with a repeat sign at the end of a line when the next line has a
    new key or time. The first and the last bar of every piece may be short (upbeat and
    its rest): neither the risk model nor the vote's fill check holds that against them.
  - A repeat starts at the left barline of its bar (homr `ours` f859183: it stood one bar
    late). `voices.ly` writes the sign before the bar, one sign where a repeat ends and
    the next starts, and key and `\partial` where a piece starts inside the file. Repeat
    signs and double barlines the reader was sure of are no longer listed.
  - homr puts a note whose own notehead lies in the other staff of the system on that
    staff (`ours` ead260f, sign `homr.staff_moved`): the tenor note under a breath mark
    that came out on the upper staff. Taizé photos 1,237 -> 1,241 of 1,356 staff-bars,
    bench unchanged.
  - Notes are named by the key in the list (G#4 in A major, not Ab4), and a line written
    by hand that has a natural where the key has a sharp or flat is listed
    (`fix.natural_in_key`): a line names every pitch in full.
  - The picture of a bar has a ring on every note that was read, with its name, in the
    colour of its voice, and one where each note of a suggestion would stand (worked out
    from the clef and the staff lines). Four voice names for two staffs name them in
    pairs ("T / B"). A note that the reader saw at a place outside the picture gets no
    ring; the line below the picture names it (27 Dec 2026: the picture looked as if the
    note had not been read).
  - The list starts with "Only bars with a sign of doubt" ticked where a bar carries
    one; the line below the filters says how many places match. Lines of words and what
    is said about a page or a part show once the box is unticked, and it stays unticked
    when the job runs again (not when the page is loaded anew).
  - Open: two of the five breath marks were read as fermatas; the brackets of first and
    second endings are not read; map reader v4 reads notes into repeat signs, so its word
    is withdrawn on such a line; words of the second song were laid under bars of the first.
- **The farm's newer vote rules, the clef check and carried clefs (26 Dec 2026).** The
  reader stage asks the farm for `e11-reader` by name, so it reads with the rule the farm
  has (`r6c+tie+fill+hrange+lfit+tieg`, clef option `confirmed`) without a change here.
  What the service adds:
  - `[server] carry = yes` (`omrpipe/carry.py`): homr writes into its layout what every
    line starts with (`--line-starts`), pages whose first system continues the page before
    are read a second time with the clefs of that page (`--carry-in`), the bars of a line
    without a clef get the carried clef and key as their `start` in the manifest, and the
    readers leave a line without a trusted clef open. homr writes line starts only with
    its clef/key model: `[engine homr]` needs `--clef-key-model FILE` (ck5h.onnx, 10 MB,
    not in git and not fetched by `omr-service-setup`); without it nothing happens and
    job.json `carry` says so. Every take of a page gets its own marks.
  - The list names the newer reasons: `reader.short` (the bar is shorter than the others
    of its part and a reader has a full one), `reader.no_clef`, `reader.clef_doubt` (both
    with a risk of 0.5 at least: what the readers agree on under a guessed clef confirms
    nothing), and more of the reasons a reader gives for having no word. Beside the
    checker the vote's word is still shown.
  - Measured on the 80 Taizé photo songs (1,283 bars with a truth partner; the farm's
    vote on jobs built from each reading; `accepted` = the vote confirms the bar):

    | homr reading | bars right | accepted right | accepted wrong | marked | wrong, not marked |
    |---|---|---|---|---|---|
    | service until now (f84b410) | 1,210 | 656 | 4 | 135 | 42 |
    | `ours` 7559f9a, no clef/key model | 1,214 | 658 | 4 | 134 | 41 |
    | the same with ck5h, line starts and carry | 1,214 | 686 | 4 (the same) | 133 | 41 |
    | the farm's homr-n9a options (hb0 + ck5h) | 1,210 | 684 | 4 | 135 | 46 |

    With ck5h 87 of the 89 MusicXML files of the Taizé and bench pages are byte for byte
    those without it (the NBA page gets a clef right); 28 more right bars are accepted,
    no accepted bar is lost and no wrong one added. The round-B transformer hb0 gains nothing on this material
    (bench 1,521 against 1,522 noteheads), so the service keeps homr's own transformer.
    Job 3's photo through the whole service with this configuration: 38 of 38 staff-bars
    right, 32 confirmed by the readers, 7 bars marked.
  - Fewer marks on bars the readers confirm (same day, after job 4 of the live service:
    7 of 19 bars marked, all 38 staff-bars right). Two causes, both in the review:
    - An upbeat does not fill its metre; the vote of a *variant* reading leaves it open
      for that (`fill_bad`), which counted as "the reader variants differ" (`rvx.differs`,
      +2.09). The first review lifts that veto for upbeats, the variant stage now does
      too (`out/variants.json` `fill_bad`, `risk.upbeat_variants`).
    - The risk model knows one reader's word, v4's (`reader.differs`), and v4 reads past
      a short bar. Where the vote confirms a bar and three or four of the four further
      readers have the reading's notes, the doubt of homr or of one reader alone no
      longer marks it: its risk is 0.05 at most (`review.py` `STRONG_VOTE`, `VOTE_CAP`;
      reason `vote.strong` with the risk it had, no sign of doubt by itself). A bar that
      does not fill its metre, a checker's flag, a second engine or take that differs,
      the clef signs and variant readings that differ keep their weight (the last are
      not counted on a truth set yet), and every staff of the bar needs the vote's word.
      On the seven truth sets of the farm's vote rule (26 Dec) the bars accepted with 3
      or 4 readers are wrong in 5 of 5,954
      cases (0.08 %), with 2 readers in 6 of 533, the open ones in 544 of 2,279.
    - Measured: job 4's page 7 -> 4 marked bars (first review 13 -> 5), 38 of 38 right;
      the 80 Taizé songs at the base rate of an unknown source, first review: 407 -> 374
      of 1,283 bars marked, the 54 wrong bars that were marked all still are (69 wrong
      in all). Not measured: the 80 songs after the variant stage, and prints other
      than through the vote's own numbers above.
    - A third cause was in homr (`ours` 4b9d0db): the second voice of a unison took the
      next free notehead of its column, in a system of two staffs one of the other
      staff, so the bar had a note at the wrong staff in the manifest, the readers
      could not lay it ("0 of 4 further readers") and the signs `homr.head_shared` and
      `homr.pitch_off_head` stood on right notes. Unisons now share their head and homr
      says `head=unison`, which is no sign. The readings do not change, only the
      positions. The 80 songs with it: staff-bars without a reader entry 53 -> 42,
      accepted 690 -> 693 (689 right, the same 4 wrong), marked 374 -> 364; of the 69
      wrong bars 53 are marked (two open bars lost the mark the false signs gave them,
      0.07 and 0.08 now; one gained it). The photo of job 4: 3 of 19 bars marked; with
      fewer than `variant_min_marked` (5) marked bars the variant stage does not run
      on such a page any more (with it: 2 marked).
  - `voices.ly`: a piece that starts with a full bar after a short last bar counts anew,
    and an upbeat of several note values gets its `\partial` too. Ring names grow with
    the picture. homr 7559f9a: an ending stands before the repeat of its barline.
  - Open: the variant stage reads a system alone, so its homr readings have no word on a
    carried line (they are left out there); a second reading with the carry-in is shown
    as stage "read" and can cover an earlier failure of that stage in the progress view
    (the problem stays in job.json); `staff_of_head` can move a note into a voice that
    has a rest at that place.

The risk of a bar is a probability from one model for all sources (`omrpipe/risk.py`,
`omrpipe/risk_model.json`). The signs of doubt (the reader's own probabilities, what the
detector found, a second reader, a bar that does not fill the metre) have one weight
each, the same for every source; a source differs in its base rate, the share of wrong
bars among those without a sign. One probability per sign does not carry over: "the
detector reads another rhythm" is wrong in 0 % of the bars of a born-digital score, 4 %
of an engraved vocal score and 55 % of a hand-copied one. Bars from risk 0.1 on are
marked.

- Fitted (30 Nov 2026) on 15 sources with a truth: six BWV 248 editions (partitur,
  `scripts/risk_rows.py`), four sources of Vivaldi's Gloria (`omrpipe work rows`), four
  groups of bench cases (`bench/risk_rows.py`) and phone photos of a songbook (68 checked
  bars plus the bars the map reader covers). It knows the map reader's verdict
  (`reader.agrees`, `reader.differs`, `reader.fill_bad`, from `omrpipe reader`).
  Fit again with `omrpipe risk fit ROWS...`, look at it with `omrpipe risk show`.
- How well it carries over (`omrpipe risk test ROWS...`, every source left out in turn):
  with 10 % of the right bars marked, 905 of 1,853 wrong bars are found (48.8 %, mean
  AUC 0.878; refit of 1 Dec 2026 on reader v4 / detector v9gen2 signs; the v3-era fit
  48.1 %, 0.860; without the reader's signs 45.4 %, 0.816); Sibley 89 %, Ricordi 84 %,
  the hand-copied score 39 %.
- Bench (58 wrong, 368 right staff-bars): with reader v4 results 53 wrong marked, 40
  right marked, 5 wrong left (the v3-era weights with v4: 51, 34, 7). A job without
  `omrpipe reader` gets 44, 22, 14, so run the reader. At 0.1 with the estimated base:
  Ricordi (7 movements) 70 / 82 / 11 of 81 wrong, BWV held-out 113 / 51 / 3 of 116.
  The default base for a source the model does not know is 0.71 % (was 1.43 %): there
  homr's doubt alone rarely marks a bar; the reader's disagreement does.
- Since 2 Dec 2026 the model also weighs two signs of the reading's own shape (R6b):
  `fill.long_short` +1.93 (a voice short by half its longest note, a half or longer)
  and `fill.fermata_short` +0.97; the other weights kept, the source bases fitted again.
  At 0.1 with the estimated base (Ricordi m. 2 T 84 now counted as a print variant: 80
  wrong): Ricordi 70 / 82 / 10 -> 73 / 82 / 7, BWV held-out 113 / 51 / 3 -> 113 / 53 / 3,
  bench 53 / 40 / 5 -> 53 / 42 / 5 (wrong marked / right marked / wrong left).
- The variant stage (on by default, `omrpipe/variants.py`; service `[server]
  variant_stage`, and `omrpipe work run`) reads the systems holding a bar from risk 0.02
  on again (homr on 4, the map reader on 2 transformed images) and reviews again with
  `omrpipe/risk_model.variants.json` (the R4TH stage model's weights, the two fill
  weights and the source bases fitted the same offset way, the Taizé photo rows with
  their own stage words: without them the stage marked 51 % of the Taizé bars instead
  of 23 %). With it: Ricordi 74 / 50 / 6 (11.4 % of bars marked, was 14.0 %), bench
  56 / 40 / 2, BWV held-out (simulated from page variants) 114 / 57 / 2; Taizé 23.3 %.
  Cost per page it reads again (farm, one loaded Zen 2 box, homr 1 core, reader 4):
  Taizé 242, bench 294, Ricordi 414 (354 per page of the job), Requiem 993 core-s; the
  map reader is half or more of it. Without the engines homr and
  e11-reader the stage is skipped; job.json and the review summary (`variant_stage`)
  say why, and the first review stands.
- A job of a work says its source (`risk_source` in job.json, written by `omrpipe work
  job` as the work's `"work": {"name": ...}` and the source, e.g. `gloria-d/ricordi`;
  without a name the directory of work.json is used, so a copy elsewhere needs the name)
  and gets that source's base rate; any other job gets the median, and the summary
  of the list says "assumed". The order of the bars does not depend on the base rate, the
  numbers and with them the marks do. Thirty checked bars are too few to set it (the
  count of wrong bars among them is 0 to 5 by chance); a source with a truth or a second
  source is needed.
- The map reader (`omrpipe reader --job DIR`, after assemble; partitur's
  `e11c_jobread.py`, detector v9gen2 + reader, about 25 core-s per page on 4 threads, most
  of it the detector) writes `out/reader.json`: per bar whether it reads the same notes.
  Detector v7old (v5 + phone + old-print crops) instead of v5 since 30 Nov 2026: on the
  Ricordi scan (7 movements, 81 wrong choir bars) 66 wrong marked, 69 right marked, 15
  left (v5: 64, 145, 17); bench 53 / 37 / 5 (v5: 53 / 38 / 5); BWV held-out a tie.
  Since 1 Dec 2026 one general detector, v9gen2 (every training crop its own style:
  modern, old-print, Requiem-like hollow heads, phone), for scans and photos alike: bench
  53 / 37 / 5 unchanged, Ricordi m. 1/2/12 reader right 591/676 (v7old 588/666), Requiem
  hollow heads found 119 of 160 (v7old 33), Taizé photos within noise of v6photo. A
  manifest `detector` still overrides it.
  Reader v4 by default since 1 Dec 2026 (v3 fine-tuned on v9gen2 maps with real BWV,
  Gloria and Requiem bars): BWV held-out reader right 1172/1260 (v3 1162/1261), Taizé
  photos 256/355 (v3 214), Requiem bars filling the metre 56.7 % (v3 51.4 %); bench
  51 / 34 / 7 (v3 53 / 37 / 5: one synthetic photo bar, counted in two cases).
  It is a stage of every job: the service's stage "reader" (engine `e11-reader`, local
  or on the farm, music-farm `engines/e11-reader.conf`) and `omrpipe work run`, which
  runs assemble, the checker, the reader and review on a job of a work with the
  engines of the service's configuration. Bars homr read as rests only get its word
  too (the manifest lists them apart, under "empty"; the checker does not read them);
  where the reading has rests only and the reader notes that fill the bar, the bar is
  marked (`reader.notes_in_empty`, risk 0.5: on 7 Ricordi movements 2 of 3 such bars
  were wrong, both unmarked before).
  A work manifest may name the models per source (`reader_model`, `detector`, e.g. the
  photo detector `synth/model/unet_det_N_v6photo.pt`).
  review shows a disagreement as `reader.differs`; the risk model takes `reader.agrees`,
  `reader.differs`, `reader.fill_bad` as signs. Staffs: the staffs the reader's finder
  sees on a page are matched with homr's layout; one homr has nothing for and no bar
  of the reading lies on is the page item `layout.staff_missing` (risk 0.9, with a crop:
  its bars are missing from the score); a homr staff the finder does not see is
  `layout.staff_extra`, listed below the marking threshold, since the finder misses
  staffs of rests only. For a source without a fitted
  base rate review estimates it from the bars where the reader disagrees and its own bar
  fills the metre (`risk.reader_base`; not when more than 10 % of its bars do not fill
  it, where the estimate was measured to be far off). A job of a work carries the
  movement's key for the reader (job.json `key`): with the reading's key the reader
  copies a misread key signature.
- Every reader's word in the list (`omrpipe/support.py`, 23 Dec 2026): where `out/reader.json` comes
  from the four-reader vote, an item says how many readers have the notes of the reading
  (`readers`) and why the vote left the bar open (`reader.none_agrees`, `.differs`, `.shift`,
  `.tie`, `.ledger`, `.heads`, `.fill`, `.too_few`), and may carry a `suggestion`: a line for the
  option `fixes`, taken with a button. At least three readers with the graph reader have the
  same notes, none has the reading's, the bar fills the metre, and it is neither the reading moved
  by some staff steps (a clef) nor the reading with notes left out. The risks are unchanged.
  The score is never changed by itself. Suggestions against the truth, nothing (key, clefs)
  given to the readers, as in a service job:

  | set | bars | homr wrong | suggested | fixes the bar | still wrong | breaks a right bar |
  |---|---|---|---|---|---|---|
  | BWV 248 held-out | 1,259 | 112 | 23 | 21 | 2 | 0 |
  | Ricordi, 3 movements | 678 | 33 | 8 | 8 | 0 | 0 |
  | Taizé phone photos | 1,259 | 181 | 3 | 3 | 0 | 0 |

  The last two conditions were chosen on these sets (without them 5 of 8 suggestions on the first
  70 photo songs broke a right bar), so a replacement without a person needs a test on fresh pages.
  Bars wrong where all four readers agree with homr: BWV 41 of 917 (40 of them one key misread
  by homr and taken over by the readers; 1 of 877 with the key given), Ricordi 0 of 320, photos 8 of 202.
  `out/manifest.json` has no onsets: a second voice that enters inside a bar is put on its first beat
  by the reader job (123 of 1,229 photo bars). `support.correct` sets the readers' agreement right
  for the list; the risk signs still take the reader job's word.
  A second kind (`"kind": "ddot"`) is the reading's own bar with a second dot, where the reader job
  ran with `--repair ddot` (off by default) and left the bar open for the gap behind a dotted value
  and its short note. At least one reader sees two dots; the bar is marked (risk 0.5 at least).
  Looked at on the page: 74 of 74 right in Beethoven 9, 12 of 13 in other prints; the last print
  lacks the dot itself. No phone photos tested.
- Per-document adaptation (E15, `omrpipe work adapt WORK.json SOURCE`, and at the end
  of `omrpipe work run WORK.json SOURCE MOVEMENT... | all` unless `--no-adapt`; see
  `omrpipe/adapt.py`): gold bars chosen without a truth (homr and the map reader agree,
  no checker flag but `e11.unsure`, no `attr.clef_differs`, notes fill the metre; at
  least 100, at most 300 trained on), then partitur's `e11c_adapt.py plan` as one task
  of the engine `e11-adapt` (music-farm `engines/e11-adapt.conf`, 16 threads; the
  service configuration needs an `[engine e11-adapt]` section, without one the step is
  skipped and says so): labels, 300 steps from reader v4, the reader again on every
  movement, the print's style (`adapt/run/style.json`). Each movement then gets the
  adapted word in `out/reader.json` (`out/reader.base.json` keeps the word before),
  review and `work bars` again; `adapt/adapt.json` has the gold counts, the guard, the
  marked share before and after and the newly agreed bars. The guard rejects the
  adapted reader for the source when it turns checker-flagged disagreements into
  agreement more often than unflagged ones beyond chance (a sign of copying homr).
  Ricordi, 7 movements (choir truth, 81 wrong bars): wrong marked 66 → 67, right marked
  69 → 56, wrong left 15 → 14; by the reader rule homr-right marked 101 → 76 of ~1,000,
  wrong among agreed 12 / 905 → 11 / 938. Bench 53 / 37 / 5
  unchanged (one page per job: no source to adapt to). The Requiem (296 gold bars by
  the rule, but only 97 could be labelled: on the 1-bit print 381 of 990 staff strips
  fail the strip check) and the Taizé photos (91 labelled on two-voice staves) stay
  below 100 and are not adapted; the Requiem's review says "hard print: 68 % of bars
  marked". Cost per source on 16 Zen 2 threads: labels 401 s wall (Ricordi, 41 pages)
  to 1,824 s (Requiem, 127 pages, 7 core-hours), training 927 s (2.9 core-hours),
  reading again 145 s; bmw1 twice gave the same model, readings and reviews.
  Every review summary has `marked_share` (marked bars with notes, 95 % interval); above
  30 % (and from 30 bars on) it says "hard print: X % of bars marked".
- On the bench (cases the model was fitted on): 46 of 56 wrong staff-bars marked and 32
  of 370 right ones (before: 53 and 78 with "any sign"); in the order of the list the
  same or more wrong bars come first (found with 10 % / 21 % of the right bars marked:
  82 % / 100 %, before 82 % / 95 %).

Weak spots that the numbers show: full-score pages with many staffs (157 of 213 and
178 of 231 notes; the first system of each is read with too few staffs, which the
second reader reveals), synthetic pages with unusual time signatures (the time
signature is misread and the bar lengths with it), and piano pages with many chords.
