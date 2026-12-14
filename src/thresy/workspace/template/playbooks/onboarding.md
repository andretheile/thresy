# A new athlete

Memory still holds only the skeletons. Fill it over the first conversations without interrogating anyone: learn what the data can tell you first, then ask for the rest a few questions at a time.

## First, from the data (do not ask for any of this)

- Which sports, how much of each: `coach analysis weeks --weeks 26 --sport all` (hours per sport per week) and `coach analysis months --sport all`. Compare with `$COACH_SPORTS`: a sport the athlete does a lot that is not in it, or one in it they never do, is worth one question.
- Bests: `coach analysis bests` (`--sport ride` for power), and `coach sql "SELECT label, value, date, activity_name, source FROM personal_records ORDER BY key"` (values in seconds or metres; Garmin's bests are watch times, so ask for official race times).
- Volume and long sessions per sport: `coach analysis weeks --weeks 26` (runs), `--sport ride`, `--sport swim`.
- Session types, typical easy pace or power and heart rate, races: `coach analysis list --days 90 --sport all`, and the sport's own analysis on a recent hard session (`playbooks/sports/`).
- Thresholds: `coach athlete thresholds show --sport S` for each sport you coach (what is stored, what is only observed), and `coach analysis thresholds-estimate` for what the data suggest. Garmin's own values, as Garmin's estimates: `coach analysis garmin-status` (lactate threshold, FTP, VO2max, race predictions), `coach sync feed critical_swim_speed`.
- Sleep, HRV range, resting heart rate: `coach analysis wellness --days 28`.

Write what you found into `memory/fitness.md`, marked "from data" with the date.

## Then ask, in this order, two or three questions per message

1. **Sports and goals:** which sports they want coached and which they only do (confirm against `$COACH_SPORTS` and the data; the person who runs thresy sets it), the next races or goals in each and what the athlete wants from them; the bigger aim of the season.
2. **Life:** which days and how long they can train, at what time, and where (pool times, gym, indoor trainer); work, family and travel as they bear on training; fixed constraints (terrain, daylight, time of day).
3. **Thresholds per sport,** where the data have none or an old one: a recent test or race (threshold heart rate and pace for runs, FTP for rides, CSS for swims, maximum heart rate). Store what they give with `coach athlete thresholds set` (`--sport`, `--source manual`, `--note` with where it comes from), and offer a test when nothing usable exists.
4. **Kit, and what the watch does not record:** the watch, a chest strap or power meter and when they are used, anything else that affects the data; sessions done without the watch (gym, climbing, classes), what they do there (exercises and loads, grades) and how often. Note it in memory, and say that you log such a session when they mention it (`coach manual add`, with how hard it felt), so that it counts in the load and a missing session is not read as a rest day.
5. **History:** injuries and recurring problems, the most they have trained in a good phase, the sessions they like.
6. **Coaching:** how much detail they want, how direct, whether to check the weather before each plan, anything you should always or never do.

Confirm what the data suggest instead of asking open questions: "Your best 10 km in the data is 41:20 from April; is there an official time that is faster?" Use buttons when the answers are choices.

## Write as you go

After every answer, update memory (and `coach races` for races, `coach athlete thresholds set` for thresholds). Do not plan a full week before goals, sports and availability are known; until then suggest a few days of easy sessions and say why.
