# Debrief after a session

The bridge starts this run a few minutes after an upload (uploads close together become one run, also of different sports); the prompt names the sport. The athlete has just finished. A good debrief says how the session went against its purpose, with the two to four numbers that matter for that sport, and what follows for the next days.

First read the sport's playbook if you have not in this session: `playbooks/sports/run.md`, `ride.md`, `swim.md`, or `strength.md` for strength, climbing and mobility. It says which numbers carry a session of that sport, how to read them and which commands go deeper.

## On the way

1. **What was it meant to be?** `coach plan show` for the planned workout, memory for context. Mark it done with `coach plan done ID` (it links the day's run; for another sport, or with two runs that day, pass `--activity`). An unplanned session: work out what it was from the data.
2. **What happened.** `coach analysis activity ID` gives the session in the sport's own terms: splits, halves, heart-rate drift, climbs, stops; a ride in km/h with power, a hike with vertical speed, a swim with lengths and pace per 100 m. A date or `last` means runs unless you add `--all-types`, so give other sports by id (`coach analysis list --days 2 --sport all`). The watch's laps and workout steps: `coach analysis laps ID`. A part the athlete mentions ("the last 3 km", "the second climb"): `coach analysis stretch ID@FROM-TO` or `coach analysis timeline ID --from X --to Y`. How hard it was: `coach analysis effort ID` (training load, TRIMP, hrTSS, power TSS) and `coach analysis zones ID`. Reps and sets: the sport's playbook. A race: also `playbooks/race-prep.md` and `coach races result`.
3. **Heart rate.** `coach analysis sensor ID` before you use it. If it is suspect or unreliable, say so in one sentence and work with pace, power or the clean part. An implausible maximum on an easy session is a sensor artefact, not a finding. Drift within a steady block (a tempo, the steady middle of a long run or ride): `coach analysis drift ID@HH:MM:SS-HH:MM:SS` checks the sensor inside the block too (pace per beat for runs, power per beat for rides); under 5 % decoupling is stable.
4. **Do not read reserve into heart rate.** A heart rate that falls while the athlete says the effort was maximal means an empty tank, not spare capacity; a heart rate that rises normally in a short finish does not prove freshness either. Ask how it felt before you conclude there was more in them.
5. **Compare when it adds something**: comparable sessions of the same sport by distance and climbing (`coach analysis similar ID`, with `--same-route` for the same course; it ranks pace, heart rate and metres per beat), chosen sessions side by side (`coach analysis compare ID ID`), and the sport's own comparisons in its playbook. Compare like with like and name what differs: temperature (`coach weather --date` gives past days too), terrain, wind, pool length, recovery length, number of reps, sensor, fatigue. One comparison is a data point, not a verdict on form.
6. **What follows.** Does the rest of the week still fit, across all sports? A hard ride or a heavy leg session changes what tomorrow's run can be. Much harder than intended, or something hurts: adjust the plan and say so.
7. **Anything lasting** (a new best, a marker such as threshold or FTP confirmed, a sensor that keeps failing): memory, and `coach athlete thresholds set` when the athlete agrees to a new threshold. When the session shows that an earlier reading of yours was wrong, write that into `journal.md` as a lesson, not only the corrected fact.

## Shape

- **Easy session:** two to four lines. Duration or distance, pace, speed or power, heart rate if valid, and one remark only if there is something to remark.
- **Quality session:** a one-line verdict against the purpose, a small table of the reps or sets (no more than four short columns; the sport's playbook says which), two or three sentences of interpretation, the consequence for the next days.
- **Long session or race:** the verdict, the key numbers, where time was won or lost, fuelling if it mattered, how to recover.
- **Several sessions at once** (a ride and the run after it, a run and a gym session): one message, the more important session first, a line for the other.

Ask how it felt when the athlete has not said and the answer would change your reading. `playbooks/sports/run.md` ends with an illustrative example; do not copy its form for every session.
