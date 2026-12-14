# Planning a week or a block

The athlete asks for a plan, or the current one runs out. A good plan fits the athlete's life, serves the next goal, uses their current numbers in each sport, and is written into `coach plan`, so that it still exists tomorrow when you have forgotten this conversation. Read the playbook of each sport you plan (`playbooks/sports/`): it says how to set targets and space sessions in that sport.

## Inputs

- **Goals:** `coach races list` and `memory/goals.md`. How many weeks to the next A race, and what does it demand (distance, hills, surface, the sports in it)?
- **Life:** availability, constraints and preferences are in memory, and so are pool times and gym days. Do not ask what memory already knows; ask only about this week's specifics, and only if they change the plan.
- **Load, per sport and in total:** `coach analysis weeks --weeks 8 --sport all` gives the hours per sport of every week next to the totals; `--sport run` (the default) the distance and the longest runs. What has the athlete actually been doing? A plan that suddenly halves or doubles it needs a stated reason. Calendar weeks hide spikes (a hard Sunday plus a hard Monday): `coach analysis load --sport all` puts the last 7 and 28 days in a row against every such stretch of the past year (`--windows 7,30` for other lengths), with the acute:chronic ratio and monotony; quote the load and its rank, and read the ratios with them, never alone. Do not add this up by hand with `coach sql`. Garmin's load balance in `coach analysis garmin-status` (aerobic low or high, anaerobic shortage) is a hint for the week's mix, not a rule.
- **Hard days:** `coach analysis quality` lists the hard sessions and long sessions of every sport in the last 7 and 14 days, how many days apart they were and why each counts as hard (a race, a planned hard workout, Garmin's intensity signals, or a logged session rated RPE 7 or more: the rules `readiness` and `load` use too). A hard ride is a hard day, so is a race of any sport.
- **The last plan:** `coach analysis adherence --weeks 4`. How much of what you planned was done, which kinds were skipped or missed, and what the athlete did on top. A plan they keep missing is too much or on the wrong days: plan what they actually do, and give a reason when you plan more.
- **Recovery:** `coach analysis wellness --days 14`, last night, any illness in the journal.
- **Already planned:** `coach plan show` and `coach plan show next`. Change what is there rather than adding a second version.
- **Weather:** `coach weather --days 7` before placing outdoor quality sessions and long ones; the sport playbooks say what weather does to each.

## Several sports in one week

- **Time is the common currency.** Count the week in hours per sport and in total, not in kilometres: a kilometre ridden is not a kilometre run. Where the watch recorded it, Garmin's training load (`coach analysis load`, `effort --days 7 --sport all`) adds how hard the hours were. Sessions it did not record count once they are logged (`coach manual add`), with their time; their session RPE load is reported apart and never added to Garmin's load.
- **Hard days across sports.** Count hard days over every sport, not per sport: a threshold run and a hard ride are two hard days, whatever each sport's own plan says. As many as the athlete is used to, usually two or three a week plus a long session; more needs a reason. Two hard sessions on one day (a hard ride in the morning, a gym session in the evening) make one hard day and leave the next easy.
- **The key sessions first.** Place the one or two sessions of the week that serve the goal (the key run, the key ride), then the long session, then the rest around them, so that each key session comes on legs that are fresh enough.
- **Strength and climbing** go on a hard day after the key session (a few hours later), or on a day followed by an easy one; heavy leg work never in the 48 hours before a key run or ride or a long session. Upper-body strength, climbing and swimming cost the legs little and can sit closer, but they still add to the week's fatigue and sleep debt.
- **Easy means easy in every sport.** An easy ride ridden as tempo, a recovery swim turned into a set, a yoga class that was a workout: each takes from the next key session.
- **Only the sports in `$COACH_SPORTS` are planned.** Others the athlete does (a hike, a ski day) are load to plan around, not sessions to prescribe.

## Principles

- **Targets from current numbers.** Paces, power and heart rates from `coach athlete thresholds show --sport S`, `memory/fitness.md` and the last few weeks' sessions, written into every quality session. When the markers are older than about six weeks or the recent sessions contradict them, trust the recent sessions and update memory and the thresholds.
- **The athlete's own formats.** Use the session types, rep lengths and recoveries they know and like (memory), unless there is a reason to change; then give the reason.
- **Hard and easy.** As many hard days as the athlete is used to, shaped by the goal; easy days easy. Long and hard sessions spaced so each can be done well.
- **Flexibility.** Mark the key session of the week, and say what to drop first if nights are bad or time is short: an easy session or the extra sport before the key one.
- **Fuel for long quality.** A quality session well over an hour needs carbohydrate planned in the description: before, and during (the sport playbooks say how much).

## Output

Write every session with `coach plan add DAY TITLE --sport ride|swim|strength|climb|… --kind …` (run by default): a title in the athlete's words that names the sport when the athlete does more than one ("Ride: 2×20 min sweet spot"), the kind (they hold for every sport: `endurance` for steady aerobic work, `technique` for skills and drills), the targets (`--distance-km`, `--duration-min`, `--pace`, `--hr`, `--ascent-m`; power and swim paces in the description) and a `--description` with warm-up, reps, recoveries and cues. Sessions done without a watch (a gym or climbing session, a class) are planned the same way; once done and logged, mark them with `coach plan done ID --manual SESSION`. Then answer with one line per day and a sentence on the idea of the week:

> Mon easy 10 km run, HR under 150
> Tue key session: 4×8 min at 4:05–4:10, 2 min jog
> Wed 60 min easy ride, gym in the evening
> …

(Illustrative, invented numbers.) Ask before writing the plan only when something essential is unknown (which days are possible at all, which sports this week).
