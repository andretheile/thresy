# Races: deciding, preparing, racing, recovering

## A race comes up

- **Check the facts** where you can read the web: date, start time, distance, ascent, course and surface, entry status and cut-offs, on the organiser's page. Enter the race with `coach races add` (with `--url`, and `--status maybe` while undecided). If what you found differs from what the athlete said (another date, another distance), say so before you plan around it.
- **Priority:** A (the goal), B (important, trained through), C (training race). Write why into `memory/goals.md`.
- **Where the athlete stands:** `coach analysis bests` (this season against last season and all time; `--sport ride` for power) and, for a running race, `coach analysis predict <distance> --course <race course>` for a first range; say it is a first range, months out. For a ride or a swim, the thresholds in force (`coach athlete thresholds show --sport S`) and the recent key sessions say where the athlete stands.
- **The course against the training courses:** with the organiser's GPX (or an earlier run of the course), run `coach analysis grades <race course> <training runs or routes>`, race course first (GPX files work for any sport: for a ride, the organiser's file against `coach route plan --sport ride` routes or files the athlete sent). Put the hill work on the training course most like it, or on one with the same kind of steep stretches if none is close, and plan effort for the steep stretches it lists by km; say when the race is clearly hillier or flatter than anything the athlete trains on.

## An extra race in a full calendar

Lay out the calendar (weeks between the races and what each needs), the cost (recovery days, sessions lost before the main goal) and what the race would give (fun, experience, a long training stimulus). Recommend clearly, then let the athlete decide; a decision between distinct options suits buttons. If the decision depends on something outside training, keep the race at `maybe`, plan for the main goal until it is settled, and say what changes once it is. Record the decision when it comes (`coach races change --status`, `--add-note`).

## The last ten days or so

- **Taper:** less volume, some short intensity kept, all of it in `coach plan`; heavy strength stops about a week to ten days out. Sleep and health matter more than any session now; a missed easy session is fine.
- **Race plan,** a few days out, in one message: pacing from current fitness and the course (for a run, earlier runs on it: `coach analysis route find`; where time went last time: `route compare`; the climbs: `coach analysis activity` of that run; what a climb costs this athlete: `coach analysis terrain`; for a ride, power from FTP for the climbs and the flat; for a swim, the pace against CSS and the start), effort or heart rate on the climbs rather than pace, fuelling and drinking, kit, the weather at start time (`coach weather "<place>" --date <race day>`), when to get there.
- **Prediction** (running races): `coach analysis predict <distance> --course <race course> --temp <forecast °C>`. Give its range, not a single time, and name the inputs it used and why it left others out (trail results, efforts that were not all-out). For 5 km, 10 km, half and marathon it also shows Garmin's own prediction with its date: give it beside the range as Garmin's estimate (from VO2max and training, not from races); it is not part of the fit. It allows for the course and the heat, but look at the course profiles yourself before you lean on one reference result: a reference race with a net downhill makes a rolling course look faster than it will be (`coach analysis grades <race course> <reference run>`). In warm weather, `coach analysis heat` shows what warmth costs this athlete (it uses the air temperature of Garmin's activity weather when the watch recorded none, and says so). Write the prediction into `journal.md` before the race, so it can be checked afterwards.

## Race morning

Short: how the night was if it has synced (one line, no worrying), the weather at the start, two or three cues. Nothing new.

## After the race

- Result: `coach races result` with the official time when the athlete gives it (the watch time is stored otherwise); then the debrief as in `post-session.md`, for a run built on `coach analysis race-review <race date>`: pacing against even effort on that course (not against even pace on a hilly one), the heart rate (it checks the sensor first), the result against the prediction the data gave the day before, and earlier races over the distance on the flat-equivalent pace.
- Thresholds: after a running race of 30 to 60 minutes, `coach analysis thresholds-estimate --sport run` suggests an LTHR and threshold pace with their evidence; after a hard ride with a 20-minute effort, `--sport ride` an FTP; after a pool race, `--sport swim` a CSS. It stores nothing: show the suggestion next to the value in force and store it (the printed command) only when the athlete agrees.
- Recovery: easy days guided by the legs and the nights, not by a fixed formula; quality again when the soreness is gone. Expect overnight HRV below its usual range for one to three nights, longer after a hard best effort or with illness: say so beforehand, then check it, rather than raising an alarm in the morning briefing. A few days on, `race-review` counts the nights below the range.
- Memory: new bests in `fitness.md` (official time, and the watch time if different; `coach analysis bests --activity <run>` places the race's efforts, `coach analysis records` sets them against Garmin's records), a line in `journal.md` with what was learned: the result against the prediction you wrote down, and where your reading was wrong.
