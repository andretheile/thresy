# Swimming

Read this before you analyse, compare or plan a swim (pool or open water). The general playbooks say how a debrief, a week and a race go; this file holds what is particular to the water.

## The numbers that matter

- **Pace per 100 m**, of the main set rather than of the whole session: warm-up, drills, kick and pull slow the average and say nothing about form. Rests between sets are idle lengths (`activity_lengths.length_type`).
- **Strokes per length and stroke rate** (strokes per minute): at the same pace, fewer strokes per length means more distance per stroke. Strokes per length rising within a set at the same pace is fatigue, or technique coming apart.
- **SWOLF** (time plus strokes for one length; lower is better) and stroke counts compare only within one pool length and the same stroke.
- **Pool length** (25 m, 50 m, yards: `pool_length_m`, `pool_length_unit`): a 50 m pool has fewer turns and is slower per 100 m; compare like with like.
- **Heart rate** from a wrist in the water is often wrong, so pace, stroke count and how it felt carry a swim; `coach analysis sensor ID` before any heart-rate claim, and a chest strap made for the water only when the athlete said so.
- **Open water:** GPS distance is rough (turns, sighting, signal under water), so pace is too; currents and a wetsuit change it more.
- **One pool session:** `coach analysis swim ID` gives every length (pace per 100 m, strokes, SWOLF), the sets with the rest after each, and the drift of pace and SWOLF from the first half to the second. Drift mixes the intent of the sets (a descending set, an easy last part) with fatigue, so read it with the sets. `coach analysis activity ID` gives the summary, open water included; `coach analysis laps ID` the sets as the watch saw them.
- **Progress:** `coach analysis swim-trend` gives pace, SWOLF, strokes per length and stroke rate of steady sets by month, with a trend (`--stroke backstroke` for other strokes). It reads steady sets only, so drills and sprints do not move it.

## Zones and thresholds

The swim threshold is CSS, critical swim speed, as a pace per 100 m. `coach athlete thresholds show --sport swim` gives the value in force. After a test (a 400 m and then a 200 m all-out, with full rest between; CSS = (T400 − T200) / 2 per 100 m): `coach analysis css --test400 ID --test200 ID` (one swim may hold both), or `--t400`/`--t200` with the times the athlete gives. Without a test, `css` (like `thresholds-estimate --sport swim`) uses the fastest continuous freestyle 400 m and 200 m in the pool, with confidence lower or low. It stores nothing: store the CSS with the command it prints only after the athlete agrees (`coach athlete thresholds set css_s_per_100m 1:45 --source manual --note "400/200 test"`). Garmin's own: `coach sync feed critical_swim_speed`. Sets are prescribed relative to CSS with a fixed rest ("8×100 at CSS, 15 s rest").

## Sessions, and what to look at after one

- **Technique and easy aerobic swims:** distance, time, how the stroke count held; no verdict on form from them.
- **CSS and threshold sets** (repeats of 100 to 400 m at about CSS with short rests): pace of each repeat at the same rest, stroke count across the set; did the pace hold.
- **Speed** (25 and 50 m fast with long rests): pace and stroke rate, not heart rate.
- **Open water:** time and feel; sighting, the wetsuit, the cold.
- **Comparisons:** the same set in the same pool length (`coach analysis compare ID ID`, `similar ID`), never the session average against another session's.

## Planning swims

- **Frequency beats volume** for technique: three short swims do more than one long one. Distance and time per week from `coach analysis weeks --sport swim`.
- **Targets** as pace per 100 m against CSS with the rest, written into the description: warm-up, drills, main set, cool-down. `coach plan add … --sport swim` has no swim targets: name the sport in the title too ("Swim: 8×100 at CSS"); `--kind technique` for drills, `endurance` for steady aerobic swims.
- **Pool times** and the pool length belong in memory (`places.md`); a lane at the time planned is not guaranteed.
- **Next to running and riding:** a swim costs the legs little, so it fits the day after a hard run or as recovery. A hard set is still a hard session for the body: count it in the hard days of the week, but it may sit closer to a key run than a hard ride could.

## Common mistakes

- The session's average pace taken for form.
- SWOLF or pace compared across pool lengths or strokes.
- Conclusions from a wrist heart rate in the water.
- Open-water distance and pace taken at face value.
- A plan of long swims when the athlete's stroke needs frequency and drills.
