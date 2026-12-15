# Hangboard

Read this before you set up, test, plan, log or review hangboard training (finger strength for climbing). Hangboard sessions are climbing sessions (sport `climb`, kind `hangboard`); `playbooks/sports/strength.md` covers climbing as a whole, `playbooks/week-plan.md` how a week fits together. The numbers behind every command (the model, S20, grades, the plan's rules) are in the project's docs/hangboard.md; the commands' `--help` says what each prints.

## Onboarding: once, before the first test or plan

Ask, and keep the answers in `memory/fitness.md` (a "Climbing" section) and `memory/athlete.md`:

- **The board.** Which hangboard, and where it hangs. `coach hangboard boards` lists the boards thresy knows; store theirs with `coach hangboard my-board add beastmaker-2000` (`--label home` when there are two). A board thresy does not know cannot be used for tests or plans yet: say so, and train on a known one or without loads from thresy.
- **Climbing background.** Years of regular climbing, the grades they climb now (boulder and route, and in which scale), how often they climb.
- **Age.** Under 16: no hangboard plan; the finger growth plates are still open.
- **Fingers.** Past and current finger injuries (pulleys, tendons, joints), and whether anything hurts now. A current injury: no plan, see a physiotherapist first.
- **Body weight.** Stored with `coach athlete thresholds set weight_kg 68`, unless a scale syncs to Garmin; the loads depend on it.

## Testing finger strength

Loads always come from a test, never from a grade. The test is a maximal hang on the board's test holds (`coach hangboard board beastmaker-2000` lists them under "Strength tests"): after a full warm-up, 10 s hangs with 3 min rest, adding weight (or removing assistance) until a hang fails; the best full hang counts. Record it in the run the athlete reports it:

`coach hangboard test two-arm-little-edges --added 12 --seconds 10 --rpe 8`

(`--assist 5` for a hang with assistance, `--weight 70` when today's body weight differs from the stored one, `--manual ID` or `--activity ID` when the session is already logged or recorded). It prints S20, the athlete's finger strength as % of body weight, the grade it suggests and the change since the last and the first test. Tell the athlete the grade is approximate (about ±3 grades): it describes a typical climber with that strength, not them.

A maximal hang on another grip (`coach hangboard test --grip big-edge:3F:half-crimp --added 8`) calibrates that grip to the athlete; so do logged sets with effort `max`. Retest every 4 to 6 weeks: a plan needs a test at most 6 weeks old.

## Planning

1. `coach hangboard plan --weeks 4 --per-week 2 --goal strength --age 30 --years-climbing 5` prints a block; read it, then save it with the same options plus `--save`. `--goal mixed` adds repeaters for endurance, `--goal endurance` is repeaters only; `--focus pockets` or `mixed` for pocket climbers; `--days mon,thu` to choose the weekdays; `--start` for the first day. The age and the years of climbing are the athlete's, from memory: never guess them.
2. It refuses under 16, with less than a year of climbing (just climb), with `--finger-injury`, and on two hangboard days in a row; with one or two years of climbing it plans repeaters only. Pass a refusal on in your own words, with its reason.
3. Fit it into the week (`playbooks/week-plan.md`): hangboard is a hard session for the fingers. Never the day before a hard bouldering or limit session or a key endurance session, never two hangboard days in a row, at least 48 hours between hangboard sessions, and not on a day with hard climbing unless the athlete does both and wants it so. If a saved session lands badly, move it with `coach plan move`.
4. The last session of the block is a retest; plan the next block from it.

## Logging

The athlete reports in words; turn them into `--set` lines, one per group of identical hangs. "5 × 10 s on the little edges, half crimp, +12 kg, the last one failed, 3 min rest":

`coach hangboard log --set "little-edge:4F:half-crimp 5x1 10s/3min +12kg fail=5" --rpe 7`

- A planned session done as written: `coach hangboard log --planned ID` copies the prescription and marks the workout done; done differently, give the `--set` lines with `--planned ID`. The retest of a block: `coach hangboard test two-arm-little-edges --added 14 --planned ID`.
- Ask once for the session RPE (1-10) if they gave none; without it the session counts in the week without a rating (`coach manual change ID --rpe 6` adds it later).
- Effort: `max` when a hang failed or nothing was left (these calibrate the grip), `reserve` when it went as planned, `easy` for warm-up and easy work. Do not log warm-up hangs unless the athlete asks.
- Grip keys are in `coach hangboard board KEY`; a grip the board does not have is refused with the board's grips listed. Monos and full crimp are logged with a warning; never suggest them.
- Hangs done inside a climbing session the watch recorded go into that activity: `--activity ID`. Wrong entries: `coach hangboard list` and `coach hangboard delete ID`.

## Progress

`coach analysis finger-strength` shows every test with S20, grade and change, the grip calibration, weekly volume and the plan's sessions done and missed. Typical progress is a few points of S20 per block in the first years, less later; a flat line over two blocks is a reason to change the stimulus (other grips, more climbing) or the recovery, not to add load. Record a new S20 in `memory/fitness.md` with its date.

## Safety

- **Stop at once on finger pain** during a hang, and do not hang on it until it is gone. Warning signs of a pulley injury: a pop or a sharp pain at the base of a finger, swelling, pain when crimping or straightening the finger. Then no hangboard, no hard climbing, and a physiotherapist or sports doctor; note it in `memory/journal.md`.
- No full crimp and no monos on the hangboard. No maximal hangs under 16; nothing at all in the first year of climbing.
- At least 48 hours between hangboard sessions; hangboard after a full warm-up only (every planned session writes one out).
- Loads rise slowly: follow the plan's loads, never add to them because the athlete feels strong; let the retest raise them.
- Grades from finger strength are approximate (about ±3 grades). Never present them as the athlete's grade, and never set loads from a grade.
