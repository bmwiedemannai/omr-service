# Grouping test: is the engine the voting unit?

DESIGN.md ("Vote and risk") says: the engine is the voting unit, and its takes share that
one vote, because an engine repeats its mistakes on the same glyphs. This test checks the
claim on the BWV 248 voices before the vote is written.

```sh
../work/venv/bin/python -I bench/grouping/grouping_test.py     # about one minute
```

The script reads existing files only and prints the full report. It writes nothing. All
numbers below are from that report (29 Nov 2026).

## What was compared

- **Text:** the hand-checked voices in `partitur/BWV248/gemeinfrei/data/NN/voices` (the NBA
  text). What the BGA prints in each bar comes from `work/corpus/edtruth/truth.jsonl`.
- **Takes:** `bga` and `bga2`, two scans of the same BGA engraving.
- **Engines:** homr and Audiveris. gamera-omr has no reading of a voice. It read orchestra
  staves only, and those have no checked text.
- Every reading is aligned to the checked bars with `merge.align`. Bars are compared whole,
  with `merge.key`. No bar is put together from pieces.
- A bar counts only if every reading in the set has a bar there.

Of 7,884 checked bars, 7,019 have a known BGA text. Dropped: 661 bars the BGA truth does
not cover, 80 bars where the BGA text is undecided, 124 bars in voices that no longer
match `truth.jsonl`.

**Set A, the clean one: movement 1, 789 bars (545 sung).** homr and Audiveris, each on
`bga` and on `bga2`. This is the only place where a second engine read the same two takes.
The Audiveris readings come from `work/norm_excluded`. They failed the 80 % gate: 43 % and
37 % of their bars are wrong (homr: 8 % and 11 %).

**Set B, the substitute: movements 2 to 64, 6,136 bars (3,971 sung).** homr on `bga` and
`bga2`. Audiveris exists only on `nba`, another engraving of the same text. Only bars where
the BGA prints the NBA text are used. Limits: the second engine sees a different print, so
"other engine" and "other print" are mixed. And each take has one reading, so take-first
and flat are the same vote here. Set B is good for the dependence numbers and for the
winner. It cannot compare the flags of schemes 2 and 3.

The schemes:

| | Scheme | Voters |
|---|---|---|
| 1 | engine-first: each engine settles its takes (majority, tie to the first take), then the engines vote, ties to homr | engines |
| 1b | engine-shared: every reading votes with weight 1 / (readings of its engine). This is what `merge.tally` does for the scans of one edition | readings |
| 2 | take-first: each take settles its engines (ties to homr), then the takes vote | takes |
| 3 | flat: every reading has one vote | readings |

**Flag** = the voters of the scheme do not all agree. Same rule for every scheme.

## Result 1: how readings depend on each other

X is wrong. How often is Y wrong too, and how often does Y give the very same wrong bar?
Only the last column can fool a vote.

| Set | Relation | X | Y | X wrong | Y wrong when X is right | Y wrong when X is wrong | Y = X when X is wrong |
|---|---|---|---|---|---|---|---|
| B | same engine, other take | homr bga | homr bga2 | 226 | 2.0 % | 65.0 % | **50.9 %** (115) |
| B | other engine, same take | homr nba | aud nba | 166 | 16.9 % | 77.7 % | **9.0 %** (15) |
| B | same engine, other print | homr bga | homr nba | 226 | 2.5 % | 7.5 % | 2.7 % (6) |
| B | other engine, other print | homr bga | aud nba | 226 | 18.0 % | 31.9 % | 1.8 % (4) |
| A | same engine, other take | homr bga | homr bga2 | 62 | 4.4 % | 85.5 % | **75.8 %** (47) |
| A | same engine, other take | aud bga | aud bga2 | 341 | 11.6 % | 71.3 % | 25.8 % (88) |
| A | other engine, same take | homr bga | aud bga | 62 | 39.3 % | 88.7 % | **30.6 %** (19) |
| A | other engine, same take | homr bga2 | aud bga2 | 85 | 32.2 % | 80.0 % | 20.0 % (17) |

What an agreement is worth:

| Set | Agreement between | Bars that agree | Agreed bar is wrong |
|---|---|---|---|
| B | homr on two takes | 5,909 | 115 = 1.9 % |
| B | homr and Audiveris on one take (nba) | 4,978 | 15 = 0.3 % |
| A | homr on two takes | 742 | 47 = 6.3 % |
| A | homr and Audiveris on one take (bga) | 460 | 19 = 4.1 % |

- homr is wrong on both takes in 147 bars of set B. Chance would give 10.
- A second engine is not independent either. It fails in the same bars: 129 bars with both
  wrong on `nba`, where chance would give 31. But it rarely fails the same way.
- In set A, 42 of homr's 62 errors are one known defect: C natural for C sharp under the
  old soprano and tenor clefs (`merge.py --fuzzy-c`). Audiveris shares it. With that defect
  forgiven in all readings, homr repeats its wrong bar on the other take in 11 of 20 bars
  (55 %). Audiveris repeats homr's wrong bar in 0 of 20.

## Result 2: the three schemes

Set A, all bars (789):

| Scheme | Wrong winners | Wrong and not flagged | Correct but flagged |
|---|---|---|---|
| 1 engine-first | 62 | **19** | 286 (39 % of the correct bars) |
| 1b engine-shared | 64 | 12 | 340 (47 %) |
| 2 take-first | 62 | **47** | 32 (4 %) |
| 3 flat | 64 | 12 | 340 (47 %) |

Set A with C natural for C sharp forgiven:

| Scheme | Wrong winners | Wrong and not flagged | Correct but flagged |
|---|---|---|---|
| 1 engine-first | 20 | **0** | 291 (38 %) |
| 1b engine-shared | 15 | 0 | 355 (46 %) |
| 2 take-first | 20 | **11** | 6 (1 %) |
| 3 flat | 15 | 0 | 355 (46 %) |

Set B, all bars (6,136); voters are homr bga, homr bga2, aud nba:

| Scheme | Wrong winners | Wrong and not flagged | Correct but flagged |
|---|---|---|---|
| 1 engine-first | 226 | 4 | 1,064 (18 %) |
| 1b engine-shared | 182 | 4 | 1,191 (20 %) |
| 2 take-first (= flat here) | 168 | 4 | 1,205 (20 %) |
| 3 flat | 168 | 4 | 1,205 (20 %) |

The sung-bar versions are in the report. The counts hardly change, because a bar of rest
is almost never read wrong; the percentages do.

Three things follow from how the schemes are built, not from the data:

- With two engines and ties to homr, schemes 1 and 2 always pick the same winner: homr's
  own reading. Audiveris never changes the winner. The schemes differ only in the flag.
- With the same number of takes per engine, 1b and 3 are the same vote (set A).
- In set A, 12 bars have all four readings agree on the same wrong bar. No grouping flags
  those. All 12 are the C sharp defect.

What the data adds:

- Agreement of two takes says little. In set A homr agreed with itself on 47 of its 62
  wrong bars. Agreement of two engines missed 19, and none once the C sharp defect is
  taken out.
- "Tie to the first take" costs winners. In set B homr's two takes disagree in 227 bars.
  Take 1 is right in 116, take 2 in 79, neither in 32. Audiveris has the right reading in
  160 of the 227 and never backs a wrong homr reading. Letting it break the tie gives 168
  wrong winners instead of 226. In set A the same rule gains nothing: it could fix at
  most 7 bars and break at most 5, because Audiveris is weak on the BGA.
- The `merge.tally` weights go wrong when the engines have different numbers of takes. One
  Audiveris reading (weight 1) beats two homr takes that disagree (½ each): 182 wrong
  winners against 168.
- The engine flag is noisy, because Audiveris is wrong far more often than homr. It marks
  18 % (set B) to 39 % (set A) of the correct bars.

## Caveats

- **Set A is small and its second engine is weak.** One movement, 62 homr errors, 42 of
  them one defect. Audiveris on the BGA failed the production gate. Under DESIGN.md it
  would not vote there at all.
- **Set B mixes engine and print.** Audiveris reads the NBA, not the BGA. The "other
  engine, same take" number comes from the NBA scan.
- **Error or variant?** The text is the NBA's. Where homr reads both BGA scans alike and
  differs from it, the BGA could really print something else. Of the 115 such bars in set
  B, 57 have a wrong bar length, so they cannot be a variant. 2 were checked by eye, 7 are
  the C sharp defect. 49 rest on the E11 detector's verdict alone. If all 49 were real
  variants, the 50.9 % would be 37.3 % (66 of 177). That is still four times the 9.0 %
  for a second engine. The 80 bars with an undecided BGA text were dropped; some of them
  may be repeated errors too.
- **Two scans are not two photos.** `bga` and `bga2` are clean flat scans. Photos of one
  page differ more in light, angle and focus. Their errors may be less tied than here.
- **Shared steps after the engine.** Both engines go through `norm.py` (forced clef and
  key, octave shift). Where homr and Audiveris agree on a wrong bar of the same take, it
  is a whole bar moved by an octave or by staff steps (12 of the 15 `nba` bars) or the C
  sharp defect (all 19 `bga` and all 17 `bga2` bars). These look like clef and key errors,
  not single misread notes. The script cannot tell whether the engines or `norm.py` made
  them.
- **Alignment uses the checked text.** The service will align by position on the page.
  Bars where a reading has no partner are dropped (14 in set A, 72 in set B).
- **The text is not independent of the readings.** It started as a vote of these readings
  and was then checked by hand. Errors left in it favour the readings.
- Errors come in clusters (one voice, one page). The bars are not independent samples, so
  no confidence intervals are given. Voices are one note at a time; chords are not tested.

## Conclusion

Yes, with two corrections. The data supports the core claim: two takes read by one engine
are not independent evidence. When homr is wrong on one scan it gives the very same wrong
bar on the other scan in half of the cases (51 % in set B, 76 % in set A), against 9 % for
a second engine on the same scan. So takes must not confirm each other: a flag built on
take agreement missed 47 of 62 wrong bars, a flag built on engine agreement missed 19, and
0 of 20 without the one known C sharp defect. The corrections: first, "takes share the
engine's vote" has to be spelled out. Splitting the vote as `merge.tally` does is a flat
vote when the engines have equal takes, and it lets one Audiveris reading beat two homr
takes that disagree. Second, when an engine's takes disagree, the other engine should
choose between them before the lower take number does; that alone removes 58 of 226 wrong
winners in set B. The second engine is also not independent in *where* it fails, only in
*how*, and the engine flag marks 18 to 39 % of the correct bars, so it is a signal for the
risk number, not a review list by itself.
