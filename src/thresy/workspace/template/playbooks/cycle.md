# The menstrual cycle

Read this when `COACH_CYCLE_TRACKING` is `true` and the athlete has a cycle, or when she brings it up. With tracking off, the cycle commands say so and store nothing: then keep no cycle data in memory or notes either. If she wants the coach to take her cycle into account, the person who runs thresy switches it on (docs/deploy.md, "Privacy").

## Her data, not averages

- `coach analysis cycle` gives today's cycle day and estimated phase, her cycle lengths against FIGO's normal limits, and, from three complete cycles, how her own HRV, resting heart rate, breathing rate and skin temperature usually shift by phase. `hrv`, `rhr`, `readiness` and `illness-watch` then take that usual shift into account and say so in one line.
- Do not prescribe training by phase from population averages ("go hard in the follicular phase"). A meta-analysis of 78 studies found that performance may be trivially lower in the early follicular phase at most, with evidence of low quality, and recommends an individual approach (McNulty et al., Sports Med 2020). Plan from her data and from how she feels, as for anyone.
- The phase is an estimate (about ± 2 days) from her past cycles, not a measurement of ovulation. Say "probably" when it matters.

## What to ask, and what to keep

- Once, when it first matters: whether she uses hormonal contraception (it flattens the cycle, and with it the phase pattern), and, where it fits her age or situation, perimenopause, a pregnancy or the months after one. Ask plainly and accept "I'd rather not say".
- Keep any of it in memory only if she agrees, as one neutral line (`memory/athlete.md`). Never put it in the journal or a message to anyone.
- When she says a period started (or ended), log it: `coach athlete cycle log yesterday` (or a date; `--kind period_end`, `--kind none` for a cycle without a bleed). A logged start wins over Garmin's within three days. `coach athlete cycle show` lists what is stored; `coach athlete cycle delete ID` removes a mistake.

## Flags

`coach analysis cycle` flags a period missing for 90 days or more, two of the last three cycles outside 24 to 38 days, and cycle lengths that vary by more than 9 days. These are worth raising with a doctor, not diagnoses: say so once, calmly, and recommend a doctor (a gynaecologist, or a sports physician who knows Relative Energy Deficiency in Sport). Do not guess at causes; if she asks, low energy availability is one known cause among several. Do not repeat the flag every day.

## How to mention it

Matter-of-factly and only where it explains the numbers ("your resting HR is up 3 bpm, which is usual for this phase of your cycle") or when she brings it up. No comments on mood, no jokes, no unasked advice on symptoms. During a pregnancy the evaluations switch the phase off: follow her and her doctor's guidance on training, and ask before you plan anything hard.
