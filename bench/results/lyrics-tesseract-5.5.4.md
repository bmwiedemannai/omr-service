# Lyrics bench: tesseract-5.5.4

The lyrics as read, against the hand-made transcription. Letters: share of the
truth's letters found in order in the reading of the same verse (case, spaces,
hyphens, punctuation ignored). Words: share of the truth's words that stand as
separate words, in order, in the reading of the same verse (syllables joined at
hyphens; a lost word space or one wrong letter loses the word). The exact rules
are at the top of `bench/lyrics.py`.

| case | verse | letters right | words right | letters read |
|---|---|---|---|---|
| aennchen | 1 | 195 of 199 (98.0 %) | 24 of 45 (53.3 %) | 196 |
| aennchen | 2 | 199 of 202 (98.5 %) | 32 of 40 (80.0 %) | 201 |
| aennchen | 3 | 200 of 202 (99.0 %) | 22 of 44 (50.0 %) | 202 |
| aennchen | 4 | 183 of 200 (91.5 %) | 29 of 43 (67.4 %) | 191 |
| aennchen | **all** | **777 of 803 (96.8 %)** | **107 of 172 (62.2 %)** | 790 |

aennchen: 7 text lines given to no verse.

## What this reader does

- Page: the photo as it is, read as grey values (OpenCV, EXIF rotation applied). No deskewing, no dewarping, no removal of music ink.
- Staff boxes: taken from the case's staff position file as given (class 1 lines, `cx cy w h` as shares of the page), sorted top to bottom; each is one system.
- Band: per system one rectangle, from 23 % to 69 % of the box height below the box top, and 10 % of the box height wider than the box on each side (cut at the page edge). These shares were set by hand on the Ännchen page (two staves of about 17 % of the box each, four verse lines between them, less room below than above because the lower staff's notes reach higher); nothing is found per page.
- Image: the grey values of the band are spread so that percentile 1 becomes black and percentile 99 white, then it is enlarged 1.5x (bicubic) and handed over as PNG.
- Tesseract: `tesseract stdin stdout -l LANGUAGE --psm 6 tsv` with the case's language, the installed language model, OMP_THREAD_LIMIT=2, no other settings, no word list, no resolution given. The words of one TSV line joined by single spaces are one text line.
- Verses: a text line is a verse line if a number of one or two digits followed by a period begins within its first four characters; that start is cut off. The verse lines of a band, top to bottom, are verses 1, 2, 3, ... The number as read is recorded but not used; where it differs from the count the line is flagged `stanza_number`. Every other text line is unassigned.
- Confidence: the mean of Tesseract's word confidences is recorded for each line; nothing is corrected or dropped because of it.

## aennchen: truth words not read

- verse 1: von tharau die mir sie ist mein und mein geld ännchen von liebe und ännchen von du meine seele mein fleisch
- verse 2: uns zu schlahn soll ännchen von mein fleisch
- verse 3: recht als ein hat ihn erst regen und wird die nach manchem leiden und ännchen von reichtum du meine fleisch und mein
- verse 4: würdest du sonne kaum kennt folgen durch ännchen von sonn sich um deines herum

## aennchen: the lines as read

Verse as assigned (`-` = to no verse), Tesseract's mean word confidence, flags, text.

System 1, band [627, 789, 2807, 1093]:

    -   28  ee | ee Wr Mn
    1   81 stanza_number  4. Ännchen von’Tha-rau ist, diemir ge-fällt, sieistmein Leben mein
    2   90  2. Käm al-les Wet-ter gleich auf unszuschlahn,wir sind gesinnt bei ein-
    3   92  3. Rechtalsein Palmenbaum ü-ber sich steigt, hatihnerst Re-genund
    4   85  4. Würdestdu gleich ein-mal von mir ge-trennt, lebtest da, wo man die
    -   39  Ä R | 1 1

System 2, band [422, 1580, 2806, 1883]:

    -   23  ae u er: LH 2 bike Au |
    1   81  1. Gut undmeinGeld. Änn-chenvon Tha-rau hat wie-der ihr Herz
    2   90  2. an-der zu stahn. Krankheit,Ver - fol-gung, Be -trüb -nis und Pein
    3   84 stanza_number  2.Sturmwind ge-beugt, so wirddie Lieb in uns mäch-tig und groß
    4   93  4. Son-nekaumkennt, ich will dir fol-gendurch Wäl-der und Meer,

System 3, band [423, 2356, 2774, 2656]:

    -   27  . m Te Mel RR 0
    1   89 stanza_number  4. auf mich ge -rich-tet in Lie-beund Schmerz. Ännchenvon Tharau,mein
    2   79 stanza_number  . 3. soN uns-rer Lie-be Ver- kno-tigung sein. Ännehenvon Tharau,mein
    3   82  3. nachmanchem Lei-denund trau-rigem Los. Annchenvon Tharau,mein
    4   91  4. Ei-sen und Ker-ker und feind-li-ches Heer. Annchenvon Tharau,mein
    -   52  “ . r - q 1 N 1

System 4, band [439, 3146, 2837, 3443]:

    1   77  3 1. Reichtum) mein Gut, da ne See - lemeinFleisch und mein Blut.
    -   22  z 4 x \ r | ke
    2   80  2. Reichtum, mein Gut, du mei-ne See- le,meinFleisch und mein Blut.
    3   87  3. Reieh-tum, mein Gut, dumei-ne See- le,meinFleischund mein Blut.
    4   62  4. Licht, meine Br mein Le-ben schließt ang pi = - n her- “e
    -   35  2 - re n R N I
