# Load and training evaluations

Training volume and load over weeks. The commands live in `thresy.analysis.commands.load`;
`coach analysis catalog --group load` lists them with the questions they answer.

Conventions shared by every command (selecting an activity, output, plots, times) and the
catalog of all evaluations: [docs/analysis.md](../analysis.md).

## `weeks`

```sh
coach analysis weeks --weeks 12
```

Monday-to-Sunday weeks by local date: number of runs, distance, time (moving time, else timer
duration), ascent (Garmin's elevation gain) and longest run; the current week is partial. Then
the year to date against the same period last year. `--all-types` counts every activity.
