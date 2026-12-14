# Riding

Read this before you analyse, compare or plan a ride (road, gravel, mountain bike, indoor trainer). The general playbooks say how a debrief, a week and a race go; this file holds what is particular to the bike.

## The numbers that matter

- **Power, when there is a power meter.** Average power, normalized power (NP: what the ride cost, surges weighed in), intensity factor (IF = NP / FTP) and TSS (hours × IF² × 100). NP above average power by more than about 5 % (variability index NP / average over 1.05) means a surging ride: fine for a group ride or hills, not for a steady endurance ride. NP means little for a short or stop-and-go ride.
- **Pw:HR decoupling** (power per heartbeat, first half against second): `coach analysis drift ID@HH:MM:SS-HH:MM:SS` for a steady block (without power it falls back to speed, which wind and terrain spoil); under 5 % is stable.
- **Heart rate** after `coach analysis sensor ID`: wrist sensors suffer on rough roads and gravel. Heart rate lags power by a minute or two, so short efforts show in power, not in heart rate.
- **Speed tells little.** Wind, drafting, terrain, surface and the bike decide it. Compare speed only on the same course in similar weather (`coach analysis similar ID --same-route`); without power, judge by heart rate and how it felt.
- **Cadence** (rpm, `avg_cadence_rpm`) explains how an effort was ridden, rarely a problem on its own.
- **Over months:** `coach analysis efficiency --sport ride` (normalized power per heartbeat of steady rides with power), `bests --sport ride` (best average power from 1 s to 5 h against last season), `heat --sport ride` (what warmth costs on the bike), `fitness --sport ride`.

## Zones and thresholds

`coach athlete thresholds show --sport ride` gives FTP, the power zones built on it, and the heart-rate zones. Heart rate on the bike usually runs a few beats lower than running at the same effort, and the maximum too: do not reuse running heart-rate zones for rides; store ride values with `--sport ride` when they are known. FTP: from a test (a 20-minute test or a ramp test the athlete did; `coach athlete thresholds set ftp_w 245 --source manual --note "20 min test"`), or suggested from the data by `coach analysis thresholds-estimate --sport ride` (95 % of the best 20-minute power; stores nothing: store it with `--source estimate` when the athlete agrees). Garmin's own: `coach sync feed cycling_ftp`, `power_zones`. An FTP older than about two months, or one the recent rides contradict, makes every IF and zone wrong: say so and suggest a test.

## Sessions, and what to look at after one

- **Endurance ride** (most of the riding): time, NP and IF (about 0.55 to 0.75), the drift of the steady part, stops. Ridden harder than planned is the common fault: say so when IF or the zones (`coach analysis zones ID`) show it.
- **Tempo, sweet spot, threshold** (for example 2×20 min at 90 to 100 % of FTP): power and heart rate per rep from the laps (`coach analysis laps ID`), or `coach analysis stretch ID@HH:MM:SS-HH:MM:SS` per rep when no lap was pressed; did power hold and how far did heart rate climb.
- **VO2max and short intervals** (3 to 8 min above FTP; sprints): power per rep and how much the last rep lost against the first.
- **Long ride:** time, the drift of the steady middle, fuelling (about 60 g of carbohydrate per hour on long or hard rides, more only when the athlete has trained to take it in), how the legs were at the end.
- **Indoor ride:** power is steady and heart rate runs higher with the heat; compare indoor with indoor.
- **Same workout or course:** `coach analysis compare ID ID`, `coach analysis similar ID --same-route`.

## Planning rides

- **Hours, not kilometres:** time and TSS per week (`coach analysis weeks --sport ride`, `coach analysis effort --days 7 --sport ride`). The long ride grows by time.
- **Targets** as power (% of FTP and watts) with heart rate as a ceiling, or heart rate and feel without a power meter. `coach plan add` has no power option: write the sport into the title ("Ride: 2×20 min sweet spot") and the targets into the description.
- **Where:** outdoors needs daylight, dry roads and little wind for quality; an indoor trainer makes intervals exact. Routes: `coach route plan --sport ride` (`gravel`, `mtb`), `playbooks/routes.md`.
- **Next to running:** a hard ride is a hard day for the legs too, and a long endurance ride is easier on them than a long run of the same time. Count both in the week (`playbooks/week-plan.md`).

## Common mistakes

- Judging a ride by its speed.
- Running heart-rate zones or a running maximum used for rides.
- NP and IF of a short or stop-and-go ride taken at face value; a stale FTP behind every number.
- Endurance rides ridden as tempo, so the hard days are not hard enough.
- Commutes left out of the load, or counted as training sessions they were not.
