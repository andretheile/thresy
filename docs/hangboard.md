# Hangboard: boards, grips, load factors and grades

`thresy.hangboard` is the finger-strength part of the coach, for boulderers and climbers. The
athlete names their hangboard. Every grip on it gets a load factor and an approximate climbing
grade, so the coach can combine grips at the athlete's level. This page defines every number,
says where it comes from, and marks what is assumed.

It ships in the core install with no extra dependency. The catalogue, the model and the
grades are a library and read-only commands without a database. The athlete's side keeps the
athlete's boards and logged hangs in the database (migration 0013): finger-strength tests, a
plan with loads from the last test, logged sessions and a per-athlete calibration of the load
factors ([The athlete's side](#the-athletes-side)).

| module | contents |
|---|---|
| `catalogue` | the board files (`boards/*.toml`), their validation, and grip expansion |
| `model` | the load factor of a grip and every constant behind it (`model.CONSTANTS`) |
| `strength` | S20, the reference strength, and the conversion of test results to it |
| `grades` | grade scales on the IRCRA axis, the strength anchors and the strength-to-grade fit |
| `cli` | `coach hangboard boards / board / grips` |
| `rules` | the constants of the athlete's side (`rules.CONSTANTS`): tests, safety, grip choice, protocols |
| `history` | S20 of every logged test, the S20 in force on a day, the per-grip calibration |
| `sets` | the `--set` line of `coach hangboard log` |
| `planner` | the plan generator behind `coach hangboard plan` |
| `store` | the athlete's rows: boards, hang groups, sessions, body weight |
| `athlete_cli` | `coach hangboard my-board / test / log / plan / list / delete` |

## Commands

```sh
coach hangboard boards [--json]
coach hangboard board KEY [--scale font|v|french|uiaa|yds] [--json]
coach hangboard grips KEY --grade G [--scale S] [--spread N] [--json]
```

These three are read-only. The athlete's side ([below](#the-athletes-side)) adds
`my-board add|list|default|remove`, `test`, `log`, `plan`, `list`, `delete`, and
`coach analysis finger-strength`.

- `boards` lists the boards: size, hold count, grip count and the level each suits.
- `board` lists every grip of a board, easiest first, sorted by load factor. Each row shows
  the hold, its depth or angle, the fingers, the grip type, the hands, the load factor, the
  approximate grade and the flags. The default scale is Font. After the table come the
  definitions, the board's open questions and its strength tests.
- `grips` lists the grips whose grade lies within `--spread` IRCRA steps of `G` (default 2;
  one step is about one grade), sorted by grade. It leaves out grips that are not prescribed.
  - `G` reads `7a` (French), `6C+` (Font), `V5`, `VIII+` (UIAA) or `5.12a` (YDS). Case tells
    Font from French.
  - With `--scale`, case does not matter, and the output uses that scale. Without it, the
    output uses the scale of `G`. A bare number several scales share (`4`, `5+`) needs
    `--scale`.
  - The `load` column is body weight on the grip, as % of what a typical climber at `G` can
    hang on it for 10 s:
    - 100% is a maximal 10 s hang at body weight;
    - above 100% needs assistance;
    - below 100% leaves room for added weight.

Errors exit with code 2 for a bad argument (unknown board, scale or grade), and 1 for a board
file that does not validate. With `--json`, errors come as `{"error": "..."}`.

### JSON

The shapes are stable: new keys may be added, existing keys keep their meaning.

`boards`: a list of

```json
{"key": "beastmaker-2000", "name": "Beastmaker 2000", "maker": "Beastmaker",
 "size_mm": [580.0, 150.0, 58.0], "holds": 25, "grips": 39,
 "level": "...", "level_grade": "7C", "level_scale": "font"}
```

`size_mm` is width, height and depth.

`board`:

```json
{"board": {"...": "as in boards"}, "scale": "font",
 "fit": {"intercept": 64.85, "slope": 3.582, "residual_sd_pct": 11.7, "anchors": 12,
         "ircra_low": 14.2, "ircra_high": 26.0, "low_label": "5", "high_label": "8A",
         "margin": 1.041},
 "grips": [GRIP, ...],
 "open_questions": [{"id": "monos", "holds": ["mono-deep-l", "..."], "text": "..."}],
 "tests": [{"id": "two-arm-little-edges", "holds": ["little-edge-l", "little-edge-r"],
            "hands": 2, "style": "lopez", "use": "..."}]}
```

`GRIP` has these fields:

```json
{"key": "little-edge:3F:half-crimp", "name": "little-edge", "label": "Little edge",
 "holds": ["little-edge-l", "little-edge-r"], "hands": 2, "use": "pair",
 "fingers": "3F", "grip": "half-crimp", "depth_mm": [15.0, 15.0], "angle_deg": [null, null],
 "load_factor": 0.78,
 "factors": {"hold": 0.918, "fingers": 0.85, "grip": 1.0, "hands": 1.0},
 "required_s20_pct": 133.4,
 "grade": {"ircra": 19.1, "label": "6C+", "band": "within", "s20_pct": 133.4},
 "prescribed": true, "flags": []}
```

- `key` is `NAME:FINGERS:GRIP`.
- `hands` is 2 or 1 (a one-arm hang).
- `use` is `pair` (one hand on each of two mirrored holds), `both` (both hands on one wide
  hold) or `one`.
- `load_factor` is the product of `factors`.
- `required_s20_pct` is the S20 needed for a graded hang at body weight; see
  [Grip grades](#grip-grades).
- `grade.band` is `below`, `within` or `above` the anchors. `grade.label` is then
  `< LOWEST`, a grade, or `> TOP`, where LOWEST and TOP are the anchors' lowest and highest
  grades in the chosen scale.
- `flags` are among `not-prescribed`, `unsafe`, `one-arm`, `uneven`, `open-question` and
  `extrapolated`; see [Grips](#grips).

`grips`:

```json
{"board": "beastmaker-2000", "scale": "font",
 "grade": {"input": "6C", "ircra": 18.7, "label": "6C", "s20_pct": 131.8, "within_data": true},
 "spread": 2.0, "grips": [GRIP + {"intensity_pct": 97.2}, ...],
 "easier": 9, "harder": 19, "not_prescribed": 8}
```

- `grade.s20_pct` is a typical S20 at that grade, from the fit.
- `intensity_pct` is the `load` column.
- `easier`, `harder` and `not_prescribed` count the grips left out.

## Board format

A board is one TOML file, `src/thresy/hangboard/boards/<key>.toml`, shipped as package data.
The loader finds every `*.toml` there. Validation lists every problem at once and refuses the
whole file, so the model never sees an implausible hold.

Top level:

| field | required | meaning |
|---|---|---|
| `format` | yes | `1` |
| `key` | yes | the file's name without `.toml` |
| `name`, `maker` | yes | the product name and maker; naming the board identifies the product, so add no logos, images or text of the maker's |
| `size_mm` | yes | width, height, depth |
| `level` | yes | for whom the board suits, in words |
| `level_grade`, `level_scale` | no | the same as a grade, e.g. `"7C"` and `"font"` |
| `sources_board` | no | sources for the size and level |
| `[sources.KEY]` | yes | `title` and `url` (`https://`) of every source a hold cites |
| `[[open_questions]]` | no | `id`, `holds`, `text`: what the sources do not settle; the grips of those holds are flagged `open-question` |
| `[[holds]]` | yes | the holds, below |
| `[[tests]]` | no | `id`, `holds`, `hands` (2 or 1), `style` (`lopez` or `torr`), `use`: the holds for a strength test |

Per hold:

| field | required | meaning |
|---|---|---|
| `id` | yes | lower case and hyphens; one of a pair ends `-l` or `-r` |
| `label` | yes | English name; holds that differ in size share the part before the last comma (`3-finger pocket, medium`) |
| `row`, `position` | yes | row from the top (1); position within the row from the outside (1) |
| `side` | yes | `left`, `right` or `centre`, as you face the board |
| `type` | yes | `edge`, `sloper`, `pocket` or `jug` |
| `fingers` | yes | how many fingers the hold takes (1-4) |
| `hands` | yes | `pair` (one hand per hold of a mirrored pair), `both` (both hands on this hold), `one` (one hand only: a one-arm hang) |
| `width_mm` | no | at least 10 mm per finger; `both` needs 150 mm |
| `depth_mm` | edges, pockets, jugs | the depth the model uses, 8 to 80 mm |
| `depth_range_mm` | when sources differ | `[min, max]` of `measured_mm` |
| `measured_mm` | no | each source's value, `{ source = mm }` |
| `back_depth_mm`, `back_depth_range_mm` | no | a deeper back part (offset pockets); for information only |
| `angle_deg`, `angle_range_deg` | slopers | slope from the horizontal, 0 to 45 degrees |
| `pair` | pairs | the mirrored hold's id |
| `asymmetric` | no | `true` when the two holds of a pair differ in depth on purpose |
| `finger_sets`, `grip_types` | no | restrict a hold's grips, when the defaults below do not fit |
| `notes` | no | anything worth knowing |
| `sources` | yes | keys of `[sources]` |

The validator checks these rules:

- ids are unique, and so is each `(row, position, side)`;
- pairs name each other and are one left and one right;
- the two holds of a pair agree in row, position, type, fingers and angle;
- their widths differ by at most 6 mm, and their depths are equal unless both are marked
  `asymmetric`;
- depths and angles are plausible, and a range holds the value used;
- the sources and open questions name existing holds and sources;
- a test uses four-finger edges, and its `hands` matches its style (`torr` is one arm).

### Adding a board

1. Measure or collect the hold depths from sources you can cite:
   - the maker's figures;
   - your own measurement;
   - public measurements, such as reviews or forum posts with numbers.

   Write thresy's own file. Do not copy another project's board file, and do not use
   workout or grade content from the maker or from apps.
2. Choose the value used. Take the maker's figure if there is one, else the median of the
   measurements; with two, take the smaller, so a grade errs on the hard side. Keep the
   spread in `depth_range_mm` and each source's value in `measured_mm`.
3. Put what the sources do not settle into `[[open_questions]]`, rather than guessing.
4. Name the test holds if the board has suitable edges: 15-25 mm, four fingers.
5. Run `uv run pytest tests/hangboard` and look at `coach hangboard board KEY`.

### The Beastmaker 2000

`beastmaker-2000.toml` has 25 holds and 39 grips, 31 of them prescribed. Its depths come from:

- the maker's product page (hold list, size, the 22 mm middle edge);
- a public-domain diagram of the holds and edge sizes (Roman Ataman);
- measurements relayed on the Mountain Project forum;
- the OutdoorGearLab review (inches converted to mm, sloper angles measured).

Hold widths are traced from the layout of the 67slopers hangboard model (MIT licence),
to about ±3 mm.

The file marks four open questions:

- whether the board has two pairs of monos or three monos;
- the asymmetric 3-finger pockets, 40 mm on the left and 20 mm on the right;
- which holds take one hand only: the centre pocket and the middle edge;
- the unmeasured angle of the sloping 2-finger pockets, for which the model uses 18 mm.

Its tests:

- the 15 mm little edges, two arms (López style);
- the 22 mm middle edge, one arm (Torr style);
- the 33 mm big edges, two arms, for climbers who cannot yet hang the little edges.

## Grips

A grip is a hold (or a mirrored pair, one hand on each) × a finger set × a grip type.
`catalogue.grips` expands only what the hold allows:

- **Finger sets**, by the fingers a hold takes:
  - 4 fingers: `4F`, `3F` (index, middle, ring);
  - 3 fingers: `3F`, `2F-IM` (index and middle), `2F-MR` (middle and ring);
  - 2 fingers: `2F-IM`, `2F-MR`;
  - 1 finger: `mono`.

  Slopers and jugs take the whole hand: only their full finger set.
- **Grip types:**
  - edges: open hand, half crimp and full crimp;
  - pockets: open hand, and half crimp only up to 25 mm deep;
  - slopers and jugs: open hand;
  - monos: open hand.
- **A pair** gets what both holds allow. For example, the uneven 3-finger pockets take no
  half crimp, because the 40 mm one is too deep for it.

Flags:

| flag | meaning |
|---|---|
| `not-prescribed` | monos and full crimp: listed, never prescribed |
| `unsafe` | full crimp |
| `one-arm` | a one-hand hold: a one-arm hang |
| `uneven` | a pair of different depths: graded by the harder hold; swap sides between sets |
| `open-question` | the board file is unsure about the hold; ask the athlete |
| `extrapolated` | a slope steeper than the 40° the data cover (the text says "beyond data") |

## The model

The load factor `f` of a grip is the share of the athlete's S20 they can hang on it:

```text
f = hold × fingers × grip type × hands
hold = depth(d) × angle(a, d)        edges, pockets, slopers
hold = JUG                           jugs
```

The reference is a 20 mm edge, four fingers, half crimp, two arms, with `f` = 1.0 by
definition. A pair of holds of different depths takes the harder one. Every constant is
defined once, in `thresy/hangboard/model.py` (`model.CONSTANTS`), with its basis:

- `definition`;
- `evidence`: a published value;
- `fit`: fitted to published data;
- `assumption`: no published value; chosen and explained.

### Depth

```text
depth(d) = (1 − exp(−d / L)) / (1 − exp(−20 / L)),    L = depth_lambda_mm = 8.3 mm
```

The curve is smooth and rises monotonically. It flattens with depth: 3 cm and 4 cm hardly
differ, which matches both studies below. It is not extrapolated below `depth_min_mm`
(8 mm), because the studies start at 10 mm and strength on deeper edges does not carry over
to very shallow ones (Bourne et al. 2011).

`L` sets the ratio of a 10 mm edge to a 40 mm edge at 0.71. That is the mean of two studies:

- Amca et al. 2012: 0.61 (1 cm against 4 cm, n = 10);
- Amca & Arıtan 2015: 0.81 (flat holds, n = 8).

Values:

| depth (mm) | 8 | 10 | 12 | 15 | 20 | 22 | 25 | 30 | 33 | 40 | 51 |
|---|---|---|---|---|---|---|---|---|---|---|---|
| depth(d) | 0.68 | 0.77 | 0.84 | 0.92 | 1.00 | 1.02 | 1.05 | 1.07 | 1.08 | 1.09 | 1.10 |

### Sloper angle

```text
angle(a, d) = exp(−(a / A0)^P) × (1 − S(d) × (1 − exp(−a / AS)))
S(d)        = LOSS / (1 + exp((d − MID) / WIDTH))
```

The first factor is the steep fall of force on all depths from about 30°. The second is an
extra early loss on shallow holds, which fades with depth. A slope therefore costs most on
shallow holds.

The curve is fitted to Figure 1 of Amca & Arıtan 2015: maximal one-hand pull, n = 8, mean
redpoint 7c, depths 1-4 cm, angles 0-40°. Their values were read off the figure; the
extremes, 25.18 and 49.14 kg, agree with the abstract within 0.05 kg. The fit's errors
relative to 0°: rms 0.021, maximum 0.05.

Values read off the figure (kg):

| depth | 0° | 10° | 20° | 30° | 40° |
|---|---|---|---|---|---|
| 1 cm | 39.7 | 37.3 | 34.2 | 33.5 | 25.2 |
| 2 cm | 45.6 | 42.8 | 41.7 | 39.5 | 30.5 |
| 3 cm | 46.9 | 45.7 | 45.4 | 44.0 | 32.6 |
| 4 cm | 49.2 | 46.7 | 47.1 | 44.9 | 34.1 |

Angles are handled as follows:

- above 40° (`angle_data_max_deg`), a grip is flagged `extrapolated`;
- above 45° (`angle_max_deg`), the model refuses it;
- a sloper without a depth is taken as `sloper_depth_mm` (40 mm) deep, so only its angle
  counts.

### Fingers, grip type, hands, jugs

No peer-reviewed values exist for the finger factors. They are assumptions, chosen on the
hard side so that a grade errs high rather than low. A per-athlete calibration is to
refine them.

- **3F** = 0.85. The little finger carries the smallest share of a four-finger grip
  (Vigouroux et al. 2008).
- **2F** = 0.65 for both pairs. Middle and ring exert about 60% of the four-finger force
  (Vigouroux et al. 2008). Fingers pulling without the others exceed their share in a
  four-finger grip, the force deficit (Li, Latash & Zatsiorsky 1998). No study compares
  the two pairs.
- **mono** = 0.3, about the share of the strongest finger. Monos are listed, never
  prescribed.
- **Open hand** = half crimp = 1.0. Ferrer-Uris et al. 2023 found 132.6% against 133.3% of
  body mass on a 21 mm edge; Amca et al. 2012 and Quaine & Vigouroux 2004 found no
  difference either. Full crimp is also 1.0 (an assumption): it is listed only as unsafe.
- **One arm** = 0.55 of the two-arm maximum on the same hold (an assumption).
  - With no bilateral deficit it would be 0.5. Two one-arm maxima together exceed one
    two-arm maximum.
  - No study measures both. As a cross-check, one-hand data (Devise et al. 2023, 12 mm) and
    two-arm data (Ferrer-Uris et al. 2023, 21 mm), from climbers of the same grade, agree at
    about 0.57.
- **Jug** = 1.4 (an assumption). Ferrer-Uris et al. 2023 found a large rounded hold allowed
  189.5% of body mass against 133.3% on a 21 mm edge, a ratio of 1.42.

### Hang time

Rohmert's endurance curve (Rohmert 1960) converts between hang times: T (min) at a share `r`
of the maximum is −1.5 + 2.1/r − 0.6/r² + 0.1/r³. So a maximum holds for 6 s, and 10 s
allow 0.947 of it. Using Rohmert's curve for the finger flexors is an assumption.

### Overrides

`model.load(grip, overrides)` takes a plain dict for a per-athlete calibration. It can
replace:

- a factor by name: `3F`, `2F-IM`, `2F-MR`, `mono`, `open`, `half-crimp`, `full-crimp`,
  `one-arm`, `jug`;
- a whole grip's factor, by its key (`little-edge:3F:half-crimp`).

Values must lie in (0, 3]. `Load.overridden` says whether an override applied.

### Constants

| constant | value | unit | basis |
|---|---|---|---|
| `reference_depth_mm` | 20 | mm | definition |
| `reference_duration_s` | 10 | s | definition |
| `reserve_s` | 3 | s | definition |
| `depth_min_mm` | 8 | mm | evidence |
| `depth_lambda_mm` | 8.3 | mm | evidence |
| `sloper_depth_mm` | 40 | mm | assumption |
| `jug` | 1.4 | × S20 | assumption |
| `angle_cliff_deg` | 48.75 | deg | fit |
| `angle_cliff_power` | 5.4 | - | fit |
| `shallow_angle_loss` | 0.125 | - | fit |
| `shallow_mid_mm` | 22 | mm | assumption |
| `shallow_width_mm` | 4 | mm | assumption |
| `shallow_angle_scale_deg` | 10 | deg | assumption |
| `angle_data_max_deg` | 40 | deg | evidence |
| `angle_max_deg` | 45 | deg | assumption |
| `4F` | 1 | × | definition |
| `3F` | 0.85 | × | assumption |
| `2F-IM` | 0.65 | × | assumption |
| `2F-MR` | 0.65 | × | assumption |
| `mono` | 0.3 | × | assumption |
| `half-crimp` | 1 | × | definition |
| `open` | 1 | × | evidence |
| `full-crimp` | 1 | × | assumption |
| `one-arm` | 0.55 | × | assumption |
| `rohmert` | −1.5, 2.1, −0.6, 0.1 | min | evidence |

Each constant's full source text is in `model.CONSTANTS`.

## S20: the reference strength

**S20** is the two-arm maximum for 10 s on a 20 mm edge, four fingers, half crimp. It is
the total load as % of body weight: body weight + added − assistance. A test on another
hold or for another time converts to S20 through the model:

```text
S20 = load% × duration(t → 10 s) / (depth(d) × angle(a, d) × fingers × grip × hands)
```

- `strength.lopez`, López style: two arms on any edge for 5 or 10 s, with added weight or
  assistance (López-Rivera & González-Badillo 2019).
- `strength.torr`, Torr style: one arm on 20-22 mm for 5 s. The hand's load counts against
  the one-arm share.
- `strength.board_test` runs the test a board file names, such as the Beastmaker 2000's
  little edges.

A worked example. A 70 kg climber hangs the 15 mm edges two-armed for 5 s with 14 kg added:

```text
120% × 0.947 / 0.918 = S20 of 124%
```

The conversion assumes:

- the depth curve, which carries an edge of 12-25 mm to 20 mm;
- Rohmert's curve, which carries 5 s to 10 s;
- the one-arm share of 0.55.

A per-athlete calibration is to replace the shares with the athlete's own, from tests on
two holds.

## Grades

### Scales

Grades live on the IRCRA reporting scale, 1-32 (Draper et al. 2015, *Sports Technology*
8:88-94, doi:10.1080/19346182.2015.1107081). It is an open-ended interval scale, made for
research.

thresy's own conversion places each label of five scales on that axis:

- French and YDS sit one grade per IRCRA row.
- Font, V and UIAA sit where IRCRA's table prints them, often between two rows. Their
  positions were measured from IRCRA's published table and rounded to 0.1.
- The UIAA's upper grades follow IRCRA's rule, 3.75 IRCRA steps per UIAA number.

IRCRA gives no Font or V grade below row 9. Thresy's Font scale starts at 3 (10.9), and V at
VB (8.9). The table below shows the nearest label for each row, with "-" outside a scale.
Where IRCRA prints two labels in one row (`VIII+/IX-` at 19), it shows the nearer one.

| IRCRA | French | UIAA | YDS | Font | V |
|---:|---|---|---|---|---|
| 1 | 1 | I | 5.1 | - | - |
| 2 | 2 | II | 5.2 | - | - |
| 3 | 2+ | III | 5.3 | - | - |
| 4 | 3- | III+ | 5.4 | - | - |
| 5 | 3 | IV | 5.5 | - | - |
| 6 | 3+ | V- | 5.6 | - | - |
| 7 | 4 | V | 5.7 | - | - |
| 8 | 4+ | V+ | 5.8 | - | - |
| 9 | 5 | VI- | 5.9 | - | VB |
| 10 | 5+ | VI | 5.10a | - | V0- |
| 11 | 6a | VI+ | 5.10b | 3 | V0- |
| 12 | 6a+ | VII- | 5.10c | 4 | V0 |
| 13 | 6b | VII | 5.10d | 4+ | V0+ |
| 14 | 6b+ | VII+ | 5.11a | 5 | V1 |
| 15 | 6c | VII+ | 5.11b | 5+ | V1 |
| 16 | 6c+ | VIII- | 5.11c | 6A | V2 |
| 17 | 7a | VIII | 5.11d | 6B | V3 |
| 18 | 7a+ | VIII+ | 5.12a | 6B+ | V4 |
| 19 | 7b | IX- | 5.12b | 6C | V5 |
| 20 | 7b+ | IX- | 5.12c | 7A | V6 |
| 21 | 7c | IX | 5.12d | 7A+ | V7 |
| 22 | 7c+ | IX+ | 5.13a | 7B | V7 |
| 23 | 8a | X- | 5.13b | 7B+ | V8 |
| 24 | 8a+ | X | 5.13c | 7C | V9 |
| 25 | 8b | X | 5.13d | 7C+ | V10 |
| 26 | 8b+ | X+ | 5.14a | 8A | V11 |
| 27 | 8c | XI- | 5.14b | 8A+ | V12 |
| 28 | 8c+ | XI | 5.14c | 8B | V13 |
| 29 | 9a | XI | 5.14d | 8B | V13 |
| 30 | 9a+ | XI+ | 5.15a | 8B+ | V14 |
| 31 | 9b | XII- | 5.15b | 8C | V15 |
| 32 | 9b+ | XII | 5.15c | 8C+ | V16 |

Positions on the IRCRA axis, for the scales that do not sit one per row:

- Font: 3 10.9, 4 12.1, 4+ 13.3, 5 14.2, 5+ 14.9, 6A 15.7, 6A+ 16.4, 6B 17.2, 6B+ 17.9,
  6C 18.7, 6C+ 19.4, 7A 20.4, 7A+ 21.3, 7B 22.3, 7B+ 23.3, 7C 24.3, 7C+ 25.3, 8A 26.3,
  8A+ 27.3, 8B 28.4, 8B+ 29.6, 8C 30.8, 8C+ 31.9.
- V: VB 8.9, V0- 10.9, V0 12.1, V0+ 13.3, V1 14.4, V2 15.6, V3 16.8, V4 17.9, V5 19.1,
  V6 20.3, V7 21.4, V8 22.6, V9 23.7, V10 24.9, V11 26.1, V12 27.2, V13 28.4, V14 29.6,
  V15 30.8, V16 31.9.
- UIAA: I 0.9, II 1.8, III 2.8, III+ 3.7, IV 4.6, IV+ 5.5, V- 6.4, V 7.3, V+ 8.2, VI- 9.2,
  VI 10.1, VI+ 11, VII- 12.1, VII 13.3, VII+ 14.6, VIII- 15.8, VIII 17.1, VIII+ 18.3,
  IX- 19.6, IX 20.8, IX+ 22.1, X- 23.3, X 24.6, X+ 25.8, XI- 27.1, XI 28.4, XI+ 29.6,
  XII- 30.8, XII 32.1.

`grades.label(ircra, scale)` names the nearest label; a tie goes to the lower grade. More
than half a step beyond a scale's ends reads `< first` or `> last`.

### Finger strength by grade: the anchors

The fit maps S20 to a grade. Its anchors are published group means of finger strength by
grade, from open-access studies. Each is converted to S20 with the conversion above.

The anchors share these conventions:

- One-hand values use the dominant hand, which is about 2% above the mean of both hands.
- Peak force with no stated time counts as a maximum (≤ 6 s, Rohmert).
- A grade range counts at its middle.
- Load % is total load as % of body weight.

| study | group | n | grade | IRCRA | protocol | reported | load % | S20 | residual |
|---|---|---:|---|---:|---|---|---:|---:|---:|
| Augste et al. 2022 | 27 women; sport | 27 | IRCRA 14.2 ± 2.3 (lead) | 14.2 | one hand on a 23 mm rung, half crimp, standing on a force plate, 5 s | dominant hand 70.8 ± 12.7 % of body weight | 70.8 | 118.3 | +2.6 |
| Augste et al. 2022 | 25 men; sport | 25 | IRCRA 16.1 ± 2.8 (lead) | 16.1 | one hand on a 23 mm rung, half crimp, standing on a force plate, 5 s | dominant hand 85.5 ± 11.2 % of body weight | 85.5 | 142.9 | +20.4 |
| Labott et al. 2022 | 25 climbers (16 men, 9 women); mixed | 25 | IRCRA 17.5 ± 3.9 | 17.5 | one hand (dominant) on a 20 mm bar overhead, crimp, standing on a force plate, arm extended; time not stated | 464 ± 94 N at 69.7 kg body mass | 67.9 | 116.8 | −10.7 |
| Baláš et al. 2024 | 12 climbers (10 men, 2 women); sport | 12 | IRCRA 19 ± 4 (lead) | 19 | one hand (dominant) on a 23 mm rung, half crimp, standing, arm overhead, 5 s | 53.8 ± 17.0 kg at 68.8 kg body mass | 78.2 | 130.7 | −2.2 |
| Buraas et al. 2025 | 19 men; sport | 19 | French 7b+ (mean redpoint; range 6b+ to 8c) | 20 | two arms on a 22 mm edge sloping 30°, grip self-selected, at least 5 s | added 31 ± 13 kg at 75.2 kg body mass | 141.2 | 149.7 | +13.2 |
| Ferrer-Uris et al. 2023 | 25 climbers (22 men, 3 women); mixed | 25 | IRCRA 20.1 ± 3.2 | 20.1 | two-arm dead hang, 21 mm edge, crimp, 5 s, load raised in steps of 1 kg | total load 133.3 ± 14.3 % of body mass | 133.3 | 124.8 | −12.1 |
| Devise et al. 2023 | 78 climbers (56 men, 22 women); mixed | 78 | IRCRA 20.3 ± 4.3 (redpoint) | 20.3 | one hand at a time, feet on the ground, 12 mm edge, half crimp or open (self-selected), 6 s, force over 4 s around the peak | 1.25 ± 0.24 × body weight, both hands summed | 62.5 | 128.1 | −9.5 |
| McKellar et al. 2026 | 12 climbers (5 women), mostly boulderers; boulder | 12 | IRCRA 21 ± 1.6 (boulder; lead 17) | 21 | one hand (dominant) on a 20 mm edge, crimp self-selected, elbow 90-120°, pulled on a force gauge; time not stated | 0.750 ± 0.138 × body mass | 75.0 | 129.1 | −11.0 |
| McKellar et al. 2026 | 13 climbers (6 women), mostly boulderers; boulder | 13 | IRCRA 21 ± 1.1 (boulder; lead 19) | 21 | one hand (dominant) on a 20 mm edge, crimp self-selected, elbow 90-120°, pulled on a force gauge; time not stated | 0.804 ± 0.101 × body mass | 80.4 | 138.4 | −1.7 |
| Ozimek et al. 2017 | 14 men, advanced; sport | 14 | French 7c+ to 8a (redpoint range) | 22.5 | two arms on a 25 mm ledge, four fingers, straight arms, 3 s, weight on a hip belt | 1.58 ± 0.26 kg per kg body mass (total load) | 158.0 | 143.2 | −2.3 |
| Maciejczyk et al. 2022 | 13 men; sport | 13 | IRCRA 23.7 ± 3.9 (redpoint; boulder 23.6) | 23.69 | one hand (preferred) on a 23 mm hold, open hand, standing, arm overhead; time not stated | 8.57 ± 1.24 N per kg body mass | 87.4 | 146.0 | −3.7 |
| Ozimek et al. 2017 | 6 men, elite; sport | 6 | French 8b to 8c (redpoint range) | 26 | two arms on a 25 mm ledge, four fingers, straight arms, 3 s, weight on a hip belt | 1.93 ± 0.20 kg per kg body mass (total load) | 193.0 | 174.9 | +16.9 |

The conversions:

- One-hand values are divided by the one-arm share, 0.55.
- Depth: 23 mm ×1.030, 22 mm ×1.021, 21 mm ×1.011, 25 mm ×1.045, 12 mm ×0.840.
- Buraas's 30° slope converts through the angle curve: ×0.875 at 22 mm.
- Every test of 3-6 s converts to 10 s with ×0.947.

Where each anchor's numbers are:

| study | tables | licence | reference |
|---|---|---|---|
| Augste et al. 2022 | Table 3 | CC BY | *Front Sports Act Living* 4:902521 |
| Labott et al. 2022 | Tables 1-2 | CC BY | *Front Sports Act Living* 4:838358 |
| Baláš et al. 2024 | Table 1 | CC BY | *Eur J Appl Physiol*, doi:10.1007/s00421-024-05490-7 |
| Buraas et al. 2025 | Tables 1-2 | CC BY | *Eur J Appl Physiol* 125:2823, doi:10.1007/s00421-025-05802-5 |
| Ferrer-Uris et al. 2023 | Tables 1-2 | CC BY | *PeerJ* 11:e15464, doi:10.7717/peerj.15464 |
| Devise et al. 2023 | Table 1 | CC BY | *Front Sports Act Living* 5:1243354 |
| McKellar et al. 2026 | Tables 1 and 3 | CC BY-NC | *Eur J Sport Sci* 26, doi:10.1002/ejsc.70146 |
| Ozimek et al. 2017 | Tables 1-2 | CC BY | *PLoS One* 12:e0182026 |
| Maciejczyk et al. 2022 | Tables 1-2 | CC BY | *Front Physiol* 12:787902 |

Labott's value is the Tindeq peak; their force plate read 465 N.

These studies are left out:

- **Isometric pull-ups at a bent elbow** (Stien 2019 and 2021, Vereide 2022, Hermans 2022,
  Saeterbakken 2024, Andersen 2026). They measure a different construct, and it is often
  unclear whether body weight is included.
- **Dynamometer studies** summarised in a 2023 review. They are paywalled and their
  protocols are unknown.
- **Javorský 2023**, which reports no body mass.
- **Ozimek 2016**, which gives only a grade range, onsight.
- **López-Rivera & González-Badillo 2019**, which reports no strength means by grade.
- **Torr et al. 2022**. It is paywalled, and its abstract gives correlations only.
- **Draper 2021 and Fanchini 2013**, which are paywalled.

### The fit

Each anchor counts once. S20 is regressed on IRCRA, because the anchors are groups defined by
grade, and the line is inverted to read a grade from S20:

```text
S20 = 64.85 + 3.582 × IRCRA        (% body weight; 12 anchors, IRCRA 14.2-26.0)
```

The residual SD is 11.7% of body weight, about 3.3 IRCRA steps, and the largest residual is
+20.4 (Augste's men). So a grade from strength is approximate, about ±3 grades. That fits
the field: finger strength explains roughly half the variance of grade in these studies, and
technique, power endurance and body mass explain much of the rest.

Two further choices:

- **No extrapolation.** Strength below the lowest anchor reads `< 5` (Font) or `< 6b+`
  (French); above the top anchor, it reads `> 8A` (Font) or `> 8b+` (French).
- **Boulder and sport are not kept apart.** Only two anchors are boulder groups (McKellar,
  bent elbow), and both lie within the scatter of the sport anchors. Studies of bent-elbow
  pulling suggest boulderers are stronger at a given IRCRA, so the boulder grades shown err
  on the hard side. They can be split when more data exist.

### Grip grades

The grade of a grip is the grade at which a typical climber can hang it for 10 s at body
weight with about 3 s in reserve:

```text
S20 ≥ margin / f(grip),    margin = relative_load(10 s) / relative_load(13 s) = 1.041
```

`required_s20_pct` is 100 × margin / f, and the grade is read off the fit.

- Grips easier than the lowest anchor read `< LOWEST`, the lowest anchor's grade in the
  chosen scale (`< 5` in Font). The data cannot say how much easier: such a grip is not
  easy for everyone, only easier than the lowest grade the data place.
- Grips harder than the top anchor read `> TOP`, the top anchor's grade in the chosen
  scale.

On the Beastmaker 2000, the two-arm four-finger edges (big and little), the 20° and 35°
slopers and the big edges with three fingers sit below the lowest grade the data cover,
Font 5. The 15 mm little edges need about Font 5 (IRCRA 13.5), just under it. For a
climber at that level, or a beginner, they are hard; strong climbers use them with added
weight. Its 2-finger pockets and one-arm hangs lie beyond the top anchor.

## The athlete's side

The athlete names their board, tests their finger strength, gets a plan on that board with
loads from the test, logs sessions in chat and sees the progress. The coach does it all with
`coach` commands under its own role (`coach_agent`); there is no web page for it. The coach's
instructions are the workspace playbook `playbooks/sports/hangboard.md`.

### Tables

Migration 0013 adds two tables. Nothing derived (S20, grades, calibration) is stored, so a
change of the model applies to the whole history.

| table | rows |
|---|---|
| `hangboard_boards` | the athlete's boards: `board` (a catalogue key), `label` (home, gym), `is_default` (at most one active), `note`, `removed_at` (removed boards keep their history) |
| `hangboard_sets` | one group of identical hangs: `date`, the session (`manual_id` or `activity_id`, exactly one), `planned_id`, `board`, `grip` (a grip key), `hands`, `protocol` (`test`, `max-hang`, `repeater`, `other`), `sets`, `reps` (hangs per set), `hang_s`, `rest_s` (between hangs), `set_rest_s` (between sets), `added_kg` (negative: assistance), `body_weight_kg`, `effort` (`test`, `max`, `reserve`, `easy`), `failed_rep`, `note` |

A test is one hang (`protocol` and `effort` both `test`, one set of one). `failed_rep` (1 =
the first hang of the group) needs effort `max`. Hangboard sessions are climbing sessions:
sport `climb`, kind `hangboard`, in `manual_sessions` or a Garmin activity; a planned workout
of kind `hangboard` gets sport `climb`. The agent may INSERT, UPDATE and DELETE both tables.

### Commands of the athlete's side

```sh
coach hangboard my-board add KEY [--label L] [--default] [--note N]
coach hangboard my-board list [--all] | default REF | remove REF
coach hangboard test TEST [--added KG | --assist KG] [--seconds 10] [--weight KG] [--board REF]
    [--date D] [--manual ID | --activity ID] [--duration T] [--rpe 1-10] [--planned ID]
    [--scale S] [--note N]
coach hangboard test --grip KEY [--added KG | --assist KG] [--seconds S] ...
coach hangboard log --set "GRIP SETSxREPS HANG/REST/SET_REST LOAD EFFORT" [--set ...]
    [--effort max|reserve|easy] [--failed-rep N] [--protocol max-hang|repeater|other]
    [--planned ID] [--weight KG] [--board REF] [--date D] [--manual ID | --activity ID]
    [--duration T] [--rpe 1-10] [--note N]
coach hangboard plan --age N --years-climbing N [--board REF] [--start D] [--weeks 4]
    [--per-week 2] [--days mon,thu] [--goal strength|mixed|endurance]
    [--focus edges|pockets|mixed] [--finger-injury] [--weight KG] [--scale S] [--save]
coach hangboard list [--days 28]
coach hangboard delete ID
coach analysis finger-strength [--weeks 12] [--scale S]
```

Every command takes `--json`.

- **`my-board`.** `add` takes a catalogue key and refuses any other, listing the known ones.
  The first board becomes the default; the same key and label again is the same board. REF is
  a board's id, label or key. `remove` keeps the logged hangs; when the default goes and one
  board remains, that one becomes the default. `test`, `log` and `plan` use the default board
  unless `--board` names one of the athlete's boards or any catalogue key.
- **`test`** records a maximal hang on one of the board's tests (`TEST`, its `[[tests]]` id)
  and prints S20, the grade it suggests in `--scale` (default Font) with the fit's
  uncertainty (one residual SD, about ±3 IRCRA steps), and the change since the previous test
  day and the first. `--grip KEY` records a maximal hang on any grip instead, which calibrates
  that grip and prints its personal factor. Body weight: `--weight`, else the stored
  `weight_kg` in force (sport climb), else Garmin's weigh-in nearest the day within 30 days;
  without one the test is refused with how to store a weight. The hang goes into a new
  logged session (sport climb, kind hangboard, `--duration` default 30 min, `--rpe`) or into
  `--manual ID` or `--activity ID`; `--planned ID` marks the planned retest done (without
  `TEST`, its test is used).
- **`log`** stores one group per `--set` ([below](#logging-a-set)) in a new logged session
  (duration default: the planned workout's, else the hangs and rests plus 10 min of warm-up
  and 3 min between groups, rounded up to 5 min) or in `--manual ID` / `--activity ID`. A
  group identical to one already in the same session is stored once. Grips are checked
  against the board: an unknown grip is refused with the hold's grips listed; monos and full
  crimp are logged with a warning. `--planned ID` without `--set` copies the planned
  prescription (effort `reserve`, or `--effort`) and marks the workout done through the logic
  of `coach plan done --manual`, so `adherence` counts it; a planned retest is recorded with
  `test --planned`. Without a link, `adherence` and `coach plan done --activity auto` give a
  hangboard workout only a hangboard session (a logged one of kind `hangboard`, or one with
  hangboard sets), and a bouldering or other climb workout no logged hangboard session
  ([adherence](analysis/load.md#adherence)). `log` notes a Garmin climbing or strength activity of the same day,
  hangboard work the day before or after, and a new session without RPE.
- **`plan`** prints a block ([below](#the-plan)); `--save` writes each session as a planned
  workout (sport climb, kind hangboard): a title (`Max hangs, week 1/4`), the session in words
  as the description, and a `target` with `duration_min` and the machine-readable
  prescription in `target.hangboard` (`version`, `board`, `session` `max-hang`, `repeater`
  or `test`, `deload`, `week`, `weeks`, `number`, `of`, `s20_pct`, `s20_date`,
  `body_weight_kg`, `goal`, `focus`, `warmup`, `groups` (each `grip`, `hands`, `protocol`,
  `sets`, `reps`, `hang_s`, `rest_s`, `set_rest_s`, `added_kg`, `load_pct`, `intensity`,
  `effort`), `test` (the retest), `summary`). `coach plan show` prints the summary.
- **`list`** and **`delete`**: the logged groups of the last days with their ids; delete one.

Errors exit with code 2 for a bad option (also an unknown test or grip) and 1 otherwise. A
safety refusal of `plan` exits 1; with `--json` it prints `{"error": "...", "refused":
"REASON"}`, REASON one of `under-16`, `beginner`, `finger-injury`, `days-in-a-row`,
`no-recent-test`, `no-grip`.

### Logging a set

```text
GRIP SETSxREPS HANG[/REST[/SET_REST]] [LOAD] [EFFORT] [PROTOCOL] [fail=N] [one-arm]
little-edge:4F:half-crimp 5x1 10s/3min +12kg fail=5
big-edge:4F:open 4x6 7s/3s/3min -3kg
```

- `GRIP` first, then the other words in any order. `SETSxREPS`: sets, and hangs per set.
- Times: `10s`, `10`, `3min`, `3m`, `1:30`. With one hang per set the second time is the rest
  between sets (`10s/3min`); with several it is the rest between hangs, and a third one the
  rest between sets.
- `LOAD`: `+12kg` added, `-5kg` assistance, `bw` (default).
- `EFFORT`: `max` (a hang failed or nothing was left), `reserve` (default, or `--effort`),
  `easy`. `fail=N` marks hang N of the group (counted over all sets) as failed and makes the
  effort `max`.
- `PROTOCOL`: `max-hang`, `repeater` or `other`; else `--protocol`, else inferred: several
  hangs of at most 10 s with at most 10 s rest are repeaters, single hangs of 5 to 15 s that
  were not easy are max hangs, anything else is `other`.
- `one-arm`: one hand on a grip for two.

### Tests and S20 over time

A `test` row on one of its board's test grips (the holds of a `[[tests]]` entry, four
fingers, half crimp or open hand, the test's hands) is a **reference test**: it converts to
S20 with `strength.board_test`, as [above](#s20-the-reference-strength). A day's best
reference test counts for that day (a maximal test can fall short of the athlete's strength,
hardly exceed it). The S20 in force on a day is that of the newest test day on or before it,
at most `s20_max_age_days` old. `plan` needs one that young; `finger-strength` calls a retest
due after it.

### Calibration

The model's load factors are priors. The athlete's own efforts calibrate them per board, grip
and hands:

- **Observations**: a `test` on any grip other than a reference test grip
  (`coach hangboard test --grip`), and every `max` effort that is not a repeater, with a hang
  of 1 to 120 s. The total load held (`100 × (body weight + added) / body weight`) converts to
  a 10 s hang with Rohmert's curve (× `duration_factor(hang_s)`), and divided by the S20 of the
  nearest reference test day within `s20_max_age_days` (the earlier of two equally near) it is
  the athlete's factor on that grip. An effort with no test that near is counted
  (`without_test`) but not used.
- `reserve` and `easy` sets say only that the load lay below the maximum, and repeaters
  measure endurance rather than the 10 s maximum: none of them calibrates.
- **Shrinkage**: `personal = (w × prior + Σ observed) / (w + n)`, the prior counting as
  `calibration_prior_weight` (w = 2) efforts. One effort moves the factor a third of the way;
  several that agree move it close to them.
- The prior of a one-arm hang on a two-hand grip is the grip's factor × `one-arm`; such
  efforts are calibrated apart and do not override the two-hand grip.
- The personal factors of a board's grips, hung with their own hands and calibrated by at
  least one effort, become `model.load` overrides by grip key, which `plan` uses for grip
  choice and loads and `finger-strength` reports. A failed hang late in a group counts as the
  maximum at that load, which underestimates the grip after fatigue: the safe direction.

### The plan

`coach hangboard plan` builds a block of sessions on one board. Loads always come from the
latest test (at most `s20_max_age_days` old), never from a grade.

**Refusals** (exit 1): under `min_age_years`; less than `min_years_climbing` of climbing
("just climb"); `--finger-injury` (see a physiotherapist first); weekdays that put two
hangboard days within `min_rest_h` (also across the week's end, Sunday then Monday); no test
young enough. With `--save` also a session within `min_rest_h` of hangboard work already
logged or planned; the print only warns. Below `max_hangs_min_years` of climbing the plan has
repeaters only. Monos, full crimp, one-arm grips, pairs of holds of different depth and grips
whose factor is an open question are never prescribed.

**Calendar.** `--start` (default the next Monday, today included) begins week 1; each week is
seven days from there and holds the sessions on `--days` (default by `--per-week`: Tuesday;
Monday and Thursday; Monday, Wednesday and Friday). `--weeks` 2 to 6: the last week is the
deload, the last session of the block the retest.

**Sessions.** `--goal strength`: max hangs; `endurance`: repeaters; `mixed`: the second
session of each week is repeaters (with one session a week, every second week).

- **Max hangs** (the MaxHangs protocol of López-Rivera & González-Badillo 2019): `max_hang_s`
  hangs at a share of the load the athlete could hold for 13 s (3 s in reserve),
  `max_hang_rest_s` between hangs. Hangs per session by build week: `max_hang_sets`; load:
  `max_hang_load` (later build weeks repeat the third); deload `deload_sets` at
  `deload_load`. The hangs are the session's total: with two grips they are split, the first
  grip taking the odd one (4, 5, 6 are 2 + 2, 3 + 2, 3 + 3; the deload's 3 is 2 + 1), so a
  session stays at a handful of maximal hangs.
- **Repeaters**: `repeater_reps` hangs of `repeater_hang_s` on, `repeater_rest_s` off, at
  `repeater_intensity` of the 10 s maximum on the grip; `repeater_sets` by build week,
  `repeater_deload_sets` at `deload_load` in the deload; `repeater_set_rest_s` between sets.
- **Retest**: the test the latest S20 came from (on another board, that board's first test),
  with work-up hangs at `retest_steps` of the maximum the S20 predicts, then steps of
  `retest_step_kg` until a hang fails.
- **Warm-up**, written out in every session: `warmup_general_s` of general warm-up; two 10 s
  hangs at each of `warmup_steps` of the 10 s maximum on the board's easiest open-hand edge or
  jug, never above body weight, leaving out a step that lies within `warmup_min_step_pct` of
  body weight of the next one (so every step is a real increase; for a strong athlete the cap
  can leave a single step at body weight); on a max-hang day two 5 s primers at
  `warmup_primers` of the first set's load (a repeater day: one hang at the repeater load);
  2 min rest.

**Grips.** The athlete's 13 s capacity on a grip is `S20 × f / margin` (f the calibrated
factor where there is one). A grip qualifies when it lies within `grip_window_pct`, and the
one closest to `grip_target_pct` is chosen, four fingers before three on edges. Max hangs use
two grips: on edges the half-crimp grip and the same edge open-handed (another open-hand edge
if that one is outside the window); on pockets two finger sets; with `--focus mixed` a
half-crimp edge and a pocket. Repeaters use one open-hand grip, the one whose repeater load
lies closest to `repeater_target_pct`. When no grip of a kind lies in the window, the nearest
is used and the plan says so.

**Loads.** Total load = `S20 × f × share`, with `S20 × f / margin` the 13 s maximum for max
hangs and `S20 × f` the 10 s maximum for repeaters; printed as added weight or assistance,
`body weight × (total / 100 − 1)`, rounded to `load_step_kg`. Example: S20 140 %, 70 kg,
little edge (f 0.918): the 13 s maximum is `140 × 0.918 / 1.041 = 123.5 %`, 86.4 kg, so
+16.4 kg at 100 %; week 1 at 95 % is +12 kg.

### Constants of the athlete's side

Defined in `thresy.hangboard.rules`, whose `CONSTANTS` hold each one's full source text.

| constant | value | unit | basis | source |
|---|---|---|---|---|
| `s20_max_age_days` | 42 | days | assumption | retest every 4-6 weeks (common advice) |
| `calibration_prior_weight` | 2 | efforts | assumption | thresy |
| `min_age_years` | 16 | years | evidence | Morrison & Schöffl 2007; UIAA Medical Commission |
| `min_years_climbing` | 1 | years | assumption | common coaching advice |
| `max_hangs_min_years` | 3 | years | assumption | PMC10798940 (limit high-intensity hangs for beginners) |
| `min_rest_h` | 48 | h | assumption | common coaching advice |
| `grip_window_pct` | 90, 150 | % body weight | assumption | thresy |
| `grip_target_pct` | 120 | % body weight | assumption | thresy |
| `repeater_target_pct` | 100 | % body weight | assumption | thresy |
| `max_hang_s` | 10 | s | evidence | López-Rivera & González-Badillo 2019 (MaxHangs) |
| `max_hang_rest_s` | 180 | s | evidence | López-Rivera & González-Badillo 2019 (MaxHangs) |
| `max_hang_sets` | 4, 5, 6 | hangs per session | assumption | thresy |
| `max_hang_load` | 0.95, 1, 1.025 | x 13 s max | assumption | thresy |
| `deload_sets` | 3 | hangs per session | assumption | thresy |
| `deload_load` | 0.85 | x | assumption | thresy |
| `repeater_hang_s` | 7 | s | assumption | common 7/3 repeater pattern |
| `repeater_rest_s` | 3 | s | assumption | common 7/3 repeater pattern |
| `repeater_reps` | 6 | hangs per set | assumption | thresy |
| `repeater_sets` | 3, 4, 4 | sets | assumption | thresy |
| `repeater_deload_sets` | 2 | sets | assumption | thresy |
| `repeater_set_rest_s` | 180 | s | assumption | thresy |
| `repeater_intensity` | 0.65 | x 10 s max | assumption | thresy |
| `warmup_general_s` | 180 | s | assumption | thresy |
| `warmup_steps` | 0.5, 0.65, 0.8 | x 10 s max | assumption | thresy |
| `warmup_min_step_pct` | 5 | % body weight | assumption | thresy |
| `warmup_primers` | 0.8, 0.9 | x first set | assumption | thresy |
| `retest_steps` | 0.8, 0.9, 0.975 | x expected max | assumption | thresy |
| `retest_step_kg` | 2 | kg | assumption | thresy |
| `load_step_kg` | 0.5 | kg | definition | the smallest common plate |

## What is assumed

Collected from above:

- **The finger factors** (3F 0.85, 2F 0.65, mono 0.3), the **one-arm share** (0.55) and the
  **jug factor** (1.4). No peer-reviewed values exist; the athlete's own efforts refine them
  per grip ([Calibration](#calibration)).
- **The plan's numbers** beyond the max-hang time and rest: the progression over a block, the
  deload, the repeater dose, the grip window, the warm-up and the retest steps (the
  [constants of the athlete's side](#constants-of-the-athletes-side) marked `assumption`).
- **Depth curve values.**
  - Amca 2012's per-depth values were not available (only its abstract's ratio).
  - Amca 2015's values were read off a figure.
  - Both studies used a one-hand pull, not a hang.
- **The angle curve beyond 40°**, used for the 45° slopers.
- **Rohmert's curve for hang time** (5 s → 10 s and the 3 s reserve).
- **The anchors' conversions:**
  - bent elbow and one hand were counted like a straight-arm hang;
  - a peak with no stated time was counted as a maximum.
- **Board geometry the sources do not settle:** see the board file's open questions.
- **The IRCRA positions of Font, V and UIAA** were measured from IRCRA's table layout.

## Safety

- **Monos** concentrate the load on one finger's pulleys and its lumbrical. They are listed
  so the athlete recognises them, and never prescribed.
- **Full crimp** loads the A2 pulley most, several times the fingertip force (Schweizer
  2001; Vigouroux et al. 2006). It is listed as unsafe and never prescribed. Open hand and
  half crimp hang the same load.
- **Under 16:** no maximal hangs or intensive finger training. Growth-plate (epiphyseal)
  injuries of the fingers occur in adolescent climbers (Morrison & Schöffl 2007; UIAA
  Medical Commission). Pain on the back of a middle finger joint in a young climber is a
  stop sign.
- **Adults:** limit high-intensity hangs for beginners and intermediate climbers
  (https://pmc.ncbi.nlm.nih.gov/articles/PMC10798940/). Warm up first. Stop on pain or
  swelling over a pulley, a pop, or bowstringing.
- **The plan** enforces these: no plan under 16, in the first year of climbing or with an
  injured finger; repeaters only with one or two years of climbing; at least 48 h between
  hangboard sessions; a written-out warm-up in every session; loads only from a recent test
  ([The plan](#the-plan)).

## Sources

- Amca AM, Vigouroux L, Arıtan S, Berton E (2012). Effect of hold depth and grip technique on
  maximal finger forces in rock climbing. *J Sports Sci* 30:669-677.
  https://hal.science/hal-01454841
- Amca AM, Arıtan S (2015). Effect of hold sloper angle and hold depth on maximal finger
  force capacity of rock climbers. 33rd International Conference on Biomechanics in Sports
  (ISBS), Poitiers. https://ojs.ub.uni-konstanz.de/cpa/article/view/6511
- Bourne R, Halaki M, Vanwanseele B, Clarke J (2011). Measuring lifting forces in rock
  climbing: effect of hold size and fingertip structure. *J Appl Biomech* 27:40-46.
- Draper N, Giles D, Schöffl V, et al. (2015). Comparative grading scales, statistical
  analyses, climber descriptors and ability grouping: IRCRA position statement. *Sports
  Technology* 8:88-94. https://ircra.rocks/reporting-grades-in-climbing-research/
- Li ZM, Latash ML, Zatsiorsky VM (1998). Force sharing among fingers as a model of the
  redundancy problem. *Exp Brain Res* 119:276-286.
- López-Rivera E, González-Badillo JJ (2019). Comparison of the effects of three hangboard
  strength and endurance training programs on grip endurance in sport climbers. *J Hum
  Kinet* 66:183-195. https://pmc.ncbi.nlm.nih.gov/articles/PMC6458579/
- Morrison AB, Schöffl VR (2007). Physiological responses to rock climbing in young
  climbers. *Br J Sports Med* 41:852-861. https://pmc.ncbi.nlm.nih.gov/articles/PMC2658987/
- UIAA Medical Commission. Sport climbing: medical advice.
  https://theuiaa.org/documents/safety/UIAA_Medical_SportClimbing.pdf
- Quaine F, Vigouroux L (2004). Maximal resultant four fingertip force and fatigue of the
  extrinsic muscles of the hand in different sport climbing finger grips. *Int J Sports Med*
  25:634-637.
- Rohmert W (1960). Ermittlung von Erholungspausen für statische Arbeit des Menschen.
  *Int Z Angew Physiol* 18:123-164.
- Schweizer A (2001). Biomechanical properties of the crimp grip position in rock climbers.
  *J Biomech* 34:217-223.
- Vigouroux L, Quaine F, Labarre-Vila A, Moutet F (2006). Estimation of finger muscle tendon
  tensions and pulley forces during specific sport-climbing grip techniques. *J Biomech*
  39:2583-2592.
- Vigouroux L et al. (2008), on the fingers' shares of grip force, as summarised in
  https://pmc.ncbi.nlm.nih.gov/articles/PMC9483560/ (the paper itself was not read).
- Torr O, Randall T, Knowles R, Giles D, Atkins S (2022). *J Strength Cond Res* 36:2277: the
  one-arm 20 mm, 5 s test (load as % body mass, n = 229) behind `strength.torr`.
- The anchor studies, in the table above.
