# Strength, climbing and mobility

Read this before you analyse, compare or plan a strength session, a climbing session (bouldering, indoor or rock climbing) or mobility work (yoga, pilates, stretching). For an endurance athlete these mostly serve the endurance sports: economy, robustness, fewer injuries. For a climber, climbing is the sport. The general playbooks say how a debrief and a week go.

## The numbers that matter

- **Sets, reps, load and effort.** How heavy (the load, or reps left in reserve: RPE), how many sets and reps, which exercises, and how often per week. Frequency and progression over weeks matter more than any one session.
- **What the watch records:** the session's time and heart rate, and for strength often the sets and reps (`total_sets`, `total_reps`). Garmin's exercise sets, with reps and weights where the athlete entered them: `coach sync feed exercise_sets --activity ID`; its strength values: `coach sync feed one_rep_max`, `strength_benchmarks`. For climbing and mobility mostly time and heart rate.
- **What it does not record:** exercises it did not recognise, weights not entered, climbing grades and attempts, how hard it felt, a session done without the watch. Log a session without the watch in the run the athlete mentions it: `coach manual add strength 1:00 --kind gym --rpe 6` (or `climb`, `mobility`; ask once for the session RPE if they gave none), so that the week's load and hard days count it. The rest is the athlete's report: ask when it matters, and keep what lasts (the routine, a maximum, a grade level, a niggle) in memory.
- **Heart rate and Garmin's training load say little** about the cost of strength or climbing: the muscles, tendons and fingers pay, not the heart. Soreness the next days, how the legs feel in the next run and the session RPE of a logged session tell more.
- Find the sessions with `coach analysis list --days 14 --sport strength` (or `climb`, `mobility`), and the logged ones with `coach manual list --days 14`.

## Zones and thresholds

There are no training zones here; heart-rate zones of `coach athlete thresholds show` say little about a lift or a boulder. Body weight is the one stored value that matters (relative strength, climbing): `coach athlete thresholds set weight_kg 68 --note "athlete's scale"`, when the athlete gives it and no scale syncs to Garmin (a stored weight wins over Garmin's weigh-ins, so keep it current). Maximal loads and grades go into `memory/fitness.md` with their date.

## Sessions, and what to look at after one

- **Heavy strength for endurance athletes** (2 to 4 sets of 3 to 6 reps of squats, deadlifts, lunges, step-ups, calf raises, with a rep or two in reserve): the loads against last time, and how the legs feel. It improves economy without bulk when the reps stay few and heavy.
- **Plyometrics** (hops, bounds, skipping): short, on fresh legs, with full rest.
- **Core, hips, calves and feet, shoulders for swimmers:** the robustness work; consistency is the measure.
- **Bouldering and limit climbing** (short and maximal): hard for fingers, shoulders and the nervous system; **routes and volume climbing** are endurance for the forearms. Fingers and pulleys adapt more slowly than muscles: hangboard and limit sessions grow slowly, with rest days between. Hangboard training (tests, plans with loads, logging hangs) has its own playbook: `playbooks/sports/hangboard.md`.
- **Mobility, yoga, pilates:** easy ones are recovery; a hard power or hot yoga class is load.

## Planning it next to endurance

- **Hard days hard, easy days easy:** heavy lower-body strength goes on a hard day, a few hours after the key session, or on a day before an easy one; never in the 48 hours before a key run or ride or a long run.
- **New to lifting:** start light; the soreness of the first weeks costs the runs.
- **Frequency:** twice a week to build, once a week to keep it through a race season; heavy work stops about 7 to 10 days before an A race, light activation stays.
- **Climbing next to running or riding** costs the legs little, but a hard bouldering evening is still a hard session for the body: not the night before a key session when it can be avoided. Count the hours (`playbooks/week-plan.md`).
- Write the session into `coach plan add` with `--kind strength` (the sport follows), or `--sport climb` or `mobility` with a kind such as `technique`, the exercises, sets, reps and loads in the description. Done without the watch: log it (`coach manual add`) and mark it with `coach plan done ID --manual SESSION`.

## Common mistakes

- Garmin's training load or heart rate taken as the cost of a session.
- A heavy leg session the day before key intervals or a long run.
- Loads or volume raised too fast, plyometrics on tired legs, fingers trained too hard too soon.
- Strength dropped completely in the race season.
- A session the athlete mentions but the watch did not record left unlogged, and so out of the week's load.
