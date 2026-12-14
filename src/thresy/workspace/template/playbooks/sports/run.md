# Running

Read this before you analyse, compare or plan a run. The general playbooks (`post-session.md`, `week-plan.md`, `race-prep.md`) say how a debrief, a week and a race go; this file holds what is particular to running.

## The numbers that matter

- **Pace per km and heart rate, together.** Pace alone misleads on hills, trails, in heat, wind and snow: there prescribe and judge by heart rate or effort. Where Garmin gives it, grade-adjusted pace puts a hilly run on the flat (`coach analysis similar` ranks by it).
- **Pa:HR decoupling** (pace per heartbeat, first half against second): `coach analysis activity` gives it over a run after the warm-up, `coach analysis drift ID@HH:MM:SS-HH:MM:SS` for a steady block; under 5 % is stable.
- **Heart rate only after `coach analysis sensor ID`.** Wrist sensors lock on to the step rate (cadence lock), above all on trails and in races. An implausible maximum on an easy run is a sensor artefact, not a finding.
- **Cadence and stride** (`coach analysis intervals`, `timeline`) explain a change of pace; they are rarely a problem on their own.
- **Over months:** `coach analysis efficiency --sport run` (speed per heartbeat of steady runs), `heat` (what warmth costs this athlete; the air temperature of Garmin's activity weather when the watch recorded none), `fitness` (with Garmin's VO2max, endurance and hill score), `bests`.

## Zones and thresholds

`coach athlete thresholds show --sport run` gives the values in force (maximum, resting and threshold heart rate, threshold pace) and the heart-rate and pace zones built on them; observed values are labelled so. After a race of 30 to 60 minutes or a time trial, `coach analysis thresholds-estimate --sport run` suggests an LTHR and a threshold pace with their evidence and stores nothing: show the suggestion next to the value in force, and store it (the command it prints, `--source estimate`) only when the athlete agrees. Garmin's own estimate: `coach sync feed lactate_threshold`. Keep threshold pace and heart rate in `memory/fitness.md` too, with date and evidence.

## Sessions, and what to look at after one

- **Easy run:** distance, pace, heart rate if valid. Nothing more unless something stands out (heart rate high for the pace, with a reason: heat, a poor night, the start of an illness).
- **Long run:** the drift of the steady middle, the halves, fuelling when it was long; on hills effort, not pace.
- **Threshold, tempo, intervals:** `coach analysis intervals ID`: pace, heart rate at the end of the reps (last 30 s), the drop in the first minute of recovery, recovery length. Hill reps ended at slightly different points: add `--top-lap N` or `--top-point LAT,LON`. The same kind of session over months and years: `coach analysis intervals-compare`, like with like (`--first N` for the same number of reps).
- **Same course, fixed climb:** `coach analysis similar ID --same-route`, `coach analysis route find` and then `route compare` for the course, `coach analysis segments history KEY` for a stored climb.
- **Race:** `playbooks/race-prep.md`; `coach analysis race-review DATE` afterwards.

## Planning runs

- **Volume:** weekly distance and time and the longest runs from `coach analysis weeks --weeks 8`. A plan that suddenly halves or doubles them needs a stated reason.
- **Targets:** paces and heart rates from recent races and quality sessions and the thresholds in force, written into every quality session (`coach plan add … --pace 4:05-4:10 --hr …`). Hills, trails, heat: by heart rate or effort.
- **The athlete's formats:** the session types, rep lengths and recoveries they know and like (memory), unless there is a reason to change; then give it.
- **Spacing:** long run and hard sessions so each can be done well. More than two quality sessions plus a long run within 7 days needs a reason (`coach analysis quality`), and a hard ride or a heavy leg session counts against it.
- **Fuel for long quality.** A quality run well over an hour (a long threshold or race-pace run) needs carbohydrate planned in the description: before, and during at about every 30 to 45 minutes. A single gel for one and a half hours at threshold is too little.
- **Weather:** rain can make a track or a trail unusable, heat moves hard sessions to the morning, wind matters on exposed courses.
- **Routes:** `playbooks/routes.md`; a stored climb as a hard effort needs a warm-up before it.

## Common mistakes

- Paces from a textbook instead of this athlete's numbers. A target far too easy costs more trust than it saves risk.
- Reading reserve into heart rate (`post-session.md`), or a verdict from a trace `sensor` calls suspect.
- Judging a hilly, hot, windy or trail run by its pace.
- Comparing interval sessions with a different number of reps, recoveries or temperatures without saying so.
- Claiming a chest strap was or was not worn when the athlete did not say.
- Making up a missed easy run later in the week.

## A debrief, for illustration

Invented numbers; the session decides what goes in:

> Threshold done as intended: five reps within 3 s of each other.
>
> | # | Pace | HR end | Drop 60 s |
> |---|---|---|---|
> | 1 | 3:52 | 164 | 27 |
> | 3 | 3:51 | 166 | 28 |
> | 5 | 3:49 | 168 | 27 |
>
> Heart rate at the end rose 4 bpm from the first to the last rep with the same recovery: controlled, not at the limit. Thursday stays easy. How did the last rep feel?
