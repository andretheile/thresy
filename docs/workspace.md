# The coach workspace

The coding agent runs in a workspace directory: a brief, playbooks, memory files, and two
folders for files. `src/thresy/workspace/template/` is the generic template; a deployment's
workspace volume is seeded from it once (`coach workspace init`) and then belongs to the agent.
Nothing in the template names an athlete; what belongs to one athlete is seeded from `private/`
or learned in chat.

The template is package data: it is in the wheel (`pip install thresy`, then `coach workspace
init` works without a checkout), in an editable install and in the image. `COACH_WORKSPACE_TEMPLATE`
(or `coach workspace init --template DIR`) points the command at another template, for example a
copy you adapted.

```
AGENTS.md            the brief, loaded into every session (CLAUDE.md contains only @AGENTS.md)
playbooks/
  chat.md            answering a message                       named by the bridge's chat prompt
  morning-briefing.md                                          named by the briefing prompt
  post-session.md    debrief after an upload, any sport        named by the debrief prompt
  week-plan.md       planning a week or block, several sports  read on demand
  race-prep.md       deciding, preparing, racing, recovering   read on demand
  routes.md          planning a route, reading one sent        read on demand
  onboarding.md      a new athlete with empty memory           read on demand
  scripts.md         writing and keeping analysis scripts      read on demand
  cycle.md           the menstrual cycle (opt-in)              read on demand
  sports/            one per sport: metrics, thresholds,       read before analysing or
    run.md           sessions and what to look at, planning,   planning a session of it
    ride.md          common mistakes (strength.md covers
    swim.md          climbing and mobility too)
    strength.md
    hangboard.md     finger-strength tests, plans, logging     read before hangboard work
memory/              athlete.md, places.md, fitness.md, preferences.md, goals.md, journal.md
scripts/             analysis scripts the coach keeps (see "Kept analysis scripts")
out/                 files the agent makes (plots); `coach send` accepts files only from here
inbox/<date>/        files the athlete sent (the bridge writes them)
```

`out/`, `inbox/` and `scripts/` are created empty by `coach workspace init` whenever they are
missing (the bridge also creates `out/` and `inbox/` at start), so the template does not ship
them.

`AGENTS.md`, `CLAUDE.md` and `playbooks/` belong to the template: every `coach workspace init`
(the bridge runs it at each start) replaces them with the template's version, and removes the
files a newer template has retired, so a renamed playbook leaves no stale copy the coach might
still follow. In 0.3.0 `playbooks/post-run.md` became `playbooks/post-session.md`; the first
start after the upgrade reports `removed  playbooks/post-run.md (retired from the template; now
playbooks/post-session.md)` (`"removed"` in `--json`). Memory, scripts and everything else the
agent wrote are never touched.

The coach's sports are `COACH_SPORTS` (`run` unless set; docs/bridge.md). The brief opens with
them, the debrief and the week plan are written for any of them, and each sport's specifics live
in its playbook under `playbooks/sports/`; with the default the coach reads as the running coach
it was.

## Who reads what

- **`AGENTS.md`** is in the context of every run on every harness (Claude Code through the
  `CLAUDE.md` import, Codex and Cursor natively). Its length is paid on every run, so it holds
  only what every run needs: the situation, how the coach knows things, the judgment calls that
  go wrong, how it talks, the bridge mechanics, memory and limits (about 3,500 words now). It
  explains reasons rather than issuing bare rules, so the coach can apply them to cases they do
  not name.
- **Playbooks** are read when a prompt names one (`Follow playbooks/chat.md.`) or when the brief
  sends the coach there. Each says what a good result looks like, what to check on the way and
  the shape of the answer. Examples in them are marked illustrative and use invented numbers,
  because a single example tends to be copied.
- **Memory** is read in full once per session (`cat memory/*.md`) and written whenever the coach
  learns something lasting. Sessions end daily; memory and the database are all that survives.

## The contract with the bridge

The brief tells the coach, and the bridge relies on it, that

- its final reply is the chat message, and it sends nothing in between except content
  (`coach send photo|document|choice`), never status updates;
- the exact reply `NO_REPLY` sends nothing (proactive runs);
- the notes in proactive prompts (night not synced, night may be incomplete, HRV missing) are
  facts to pass on;
- earlier messages at the top of a fresh session's prompt are context, and numbers in them are
  checked before being repeated;
- "last night" is the `wellness_daily` row whose `wake_date` is today; numbers come from `coach`
  commands or SQL in the same run; anything to remember goes into `memory/` or the plan tables.

## Memory

| File | Holds |
|---|---|
| `athlete.md` | who the athlete is as it bears on training: circumstances, availability, constraints, health history, equipment |
| `places.md` | home area, routes, climbs (with segment keys), track, regular events, what weather does to them |
| `fitness.md` | bests (official vs watch), markers with date and evidence, load handled, sensor quirks |
| `preferences.md` | how they like to train and be coached; standing instructions |
| `goals.md` | goals, current phase, priorities between races, open decisions |
| `journal.md` | dated events that matter later, newest first |

Each skeleton starts with a short note on what belongs in it and how to keep it current. Rules
from the brief: write in the same run; correct an entry in place when the athlete corrects the
coach or new evidence arrives; date entries and say how sure they are; keep all files together
around 10 KB so they are read in full every session (a larger set gets cut off by the harness's
tool-output limit, which happened in a trial run); sessions, dates and results go into
`coach plan` and `coach races`, memory keeps the reasons.

Memory is plain files so it survives a harness switch and is part of the backup. Harness memory
features must stay unused; see "Findings for the deployment" below.

The budget does not hold by itself: memory can outgrow it within weeks, mostly with journal
entries and superseded facts. **`coach workspace check`** (`--json` too)
prints the size of each `memory/*.md` and the total against the budget (`--budget-kb`, default
10), plus the problems of the kept scripts that `coach workspace scripts` reports; it changes
nothing and exits 0 either way. The morning-briefing playbook runs it after the briefing is
written. When memory is over budget, the coach sends the briefing first (`coach send text`, which
is delivered while the run goes on), then compacts: journal entries older than about three
months become one summary line per month, superseded entries go, standing instructions and
open decisions stay, and it ends the run with `NO_REPLY`.

## Kept analysis scripts

For questions no `coach analysis` command answers (a climb's history with its own definition,
the reps of one session with breathing rate, a course this year against last year), the coach
writes Python against `thresy.analysis` and the database. Written once and deleted, every such
script starts from nothing in the next session, which may count slightly differently and give
slightly different numbers. So the coach keeps the scripts worth reusing in `scripts/`, and its
own evaluation tools accumulate.

- **The convention** is in `playbooks/scripts.md`, read on demand; the brief only points there
  (about 70 words: look before writing, keep what will be asked again). Keep a script
  when its question will probably come again; one question, one script; fix or replace a wrong
  script in place instead of keeping two versions, and correct what was said from it.
- **Quality, because later sessions trust a script they did not write:** it reads through the
  read-only URL (`thresy.db.connect_ro`, `COACH_DATABASE_URL_RO`), takes ids, dates and keys as
  arguments, prints what data it covered, uses the analysis functions instead of re-deriving
  pauses or the heart-rate check, and is run once more after saving to confirm it reproduces
  the answer just given.
- **The header** (a docstring, or a comment block for shell and SQL) says what question the
  script answers (first line), how to call it (`Usage:`), what its numbers mean (`Output:`),
  and, for a candidate, `Candidate:` (below).
- **The index is generated, not maintained.** `coach workspace scripts` (`--json` too) reads the
  headers on every call and prints one entry per script: the question, the usage line, a
  candidate note, and problems (no header, no `Usage:` line, does not parse as Python, a link).
  A list the coach kept by hand would drift: a session that saves a script and forgets the list
  makes it invisible, and the next one writes a second version. The header is needed anyway, so
  the index costs the coach nothing to keep and one short command to read; it is read when a
  question needs a script, not every session. Files starting with `_` are shared helper modules
  and `.` files are ignored; nothing is executed.
- **`coach workspace init`** creates `scripts/` empty when it is missing, on the first start and
  on every later one, and never writes into it; a workspace that holds only `scripts/` is not
  treated as empty, so the template is never seeded over kept scripts. The template ships no file
  in `scripts/`: a file seeded there would belong to the agent and could never be updated, so
  the convention lives in the playbook, which the template keeps current.
- **Backups** include `scripts/` as `scripts.tar.gz` next to `memory.tar.gz` (docs/backup.md);
  links are skipped there as in `memory/`, and the index reports them.

### From kept script to built-in command

A script that keeps proving useful shows that a `coach analysis` command is missing. It gets
into the repository through normal development, never through the agent, which cannot write the
installed code (`/app` is not writable for the agent user) and has no repository credentials:

1. When a kept script would help other athletes too, the coach marks it as a candidate with one
   header line, `Candidate: <what it would offer as a general command>; specific to this athlete:
   <what is still tied to them>`, which the index shows. The first time, it tells the athlete in
   one sentence that the script could become a built-in command and that they can propose it;
   it does not repeat that on later uses.
2. The owner takes the script from the workspace (`docker compose exec bridge cat
   /workspace/scripts/<name>.py`) or from a backup's `scripts.tar.gz`, and proposes it.
3. A developer rewrites it as a function in `thresy.analysis` with a `coach analysis`
   subcommand in its group module (`thresy.analysis.commands`) and a catalog entry with the
   question it answers (docs/analysis.md, "Adding an evaluation"): inputs as arguments, nothing
   from the athlete (places, coordinates, ids, paces, heart rates; also in comments), tests on
   synthetic fixtures, a section in the group's file under docs/analysis/ and a row in the
   brief's command table, then the usual review, including a check for personal data.
4. After the upgrade the brief and `coach analysis catalog` list the command, and the playbook
   tells the coach to use it and delete its own script.

Why the agent has no push access, not even for pull requests: it is the least trusted part of
the system (it has a shell, reads the web and runs on untrusted input); its scripts are written
against one athlete's private data, so names of places, coordinates, activity ids or paces can
end up in code or comments; anything published to a public repository cannot be taken back; and
code it pushed would run on the trusted side (the services, the image) after the next upgrade.
A person carrying the script over, with tests and a check for personal data, closes all four.

## The planning tools

`thresy.tools.planning_cli` adds three commands at the top level of `coach`. They work with the
agent's role (`coach_agent` may write `planned_workouts` and `races`), print text by default and
JSON with `--json`, and accept days as `YYYY-MM-DD`, `today`, `tomorrow`, `yesterday`, a weekday
(`fri`: the next one, today included) or `+N`, in the athlete's time zone (`COACH_TZ`).

- **`coach weather [PLACE]`**: Open-Meteo (free, no key). Daily rows for `--days` (default 7),
  each day first summarised in words with fixed thresholds ("rain", "windy", "frost"; listed in
  `--help` and `thresy.tools.weather`; JSON field `summary`), and hourly rows from now to 22:00 today and 6:00–22:00 tomorrow; `--date` (repeatable) picks other
  days, up to 16 ahead and 92 back (the weather during a past run). A place is a name, a name with
  a qualifier (`"Springfield, Illinois"`) or `lat,lon`; the output names the place found and
  others with the same name. Default place: **`COACH_HOME_LOCATION`** (own settings class
  `thresy.tools.weather.WeatherSettings`).
- **`coach plan`**: `show [this|next|last|DATE] [--weeks N]` puts each day's planned workouts next
  to its activities, with totals and workouts whose day passed unmarked; `add`, `change`, `move`
  (in place while the day is in the future; afterwards the original stays as `moved` and a copy
  carries on), `done` (links the day's only unlinked session of the workout's sport, or
  `--activity ID`, or a logged session with `--manual ID`), `skip`, `link`, `delete`. Every
  workout has a sport (`--sport`, default run; kind `strength` defaults to strength, `cross` to
  other); the kinds hold for every sport, `endurance` and `technique` included. `target` holds
  `distance_km`, `duration_min`, `pace`, `hr`, `ascent_m`, plus `note` and the
  `moved_from`/`moved_to` bookkeeping; `--target-json` adds other keys.
- **`coach manual`** (`thresy.tools.manual_cli`, mounted next to them; writes
  `manual_sessions`): `add SPORT DURATION [--kind] [--date] [--time] [--rpe] [--distance]
  [--note]` stores a session the watch did not record (`90min`, `1:30`, `45`; future dates,
  unknown sports and RPE outside 1-10 exit with code 2), `list [--days N]`, `change ID`,
  `delete ID`. The load group, the hard-session rules and the recovery evaluations count these
  sessions (docs/analysis/load.md, docs/analysis.md "Hard sessions").
- **`coach races`**: `list` (upcoming plus the last 60 days, or `--upcoming`, `--past`, `--all`),
  `show`, `add` (duplicates by date and name are refused), `change` (`--add-note` appends a dated
  line), `result` (`--time` with `--source official|reported`, otherwise the linked activity's
  timer time labelled `watch`; `--activity auto` links the longest run that day), `delete`.
  Status: `planned`, `maybe`, `done`, `dnf`, `dns`; priority A, B, C.

`coach route plan|show|export` (`thresy.tools.route_cli`) makes route files: candidates from a
routing service, the report of a GPX the athlete sent, a past run as a GPX file, each with a
line in words and optionally a picture. The brief lists it and sends the coach to
`playbooks/routes.md`; settings and what leaves the machine are in docs/routes.md.

## Adapting the template

- Change `AGENTS.md` only for what every run needs, and keep it short; everything situational
  belongs in a playbook. When you add a rule, add its reason.
- A new proactive trigger needs a playbook and a line in the bridge's prompt; the bridge falls
  back to a one-line instruction while the file is missing.
- Keep examples illustrative and invented, and say so next to them.
- The template is English; the coach answers in `COACH_LANGUAGE` (the prompt names it). Its name
  is `COACH_NAME`. Neither appears in the template.
- Never put anything from a real athlete into the template: no names, places, paces, heart
  rates, races, dates or quotes. Lessons from a real athlete's history go in as general lessons,
  in your own words, with the reason stated as what generally goes wrong, not as one
  deployment's past (most deployments had no coach before).

## Seeding an athlete

1. Create the workspace (`coach workspace init`), then copy the athlete's memory files over the
   skeletons. Write them in the athlete's language, one line per fact, each with its date and how
   sure it is; check facts against the database where you can.
2. Enter races and an agreed plan through the coach's own commands (`coach races add`,
   `coach races result`, `coach plan add`), with the agent's database role, in a small script
   kept in `private/` next to the memory files.
3. Without a seed, the coach follows `playbooks/onboarding.md`: it derives bests, volume and
   ranges from the data first and asks for the rest a few questions at a time.

## Trying a change with a real run

Real runs use the model subscription, so make each one count and read the transcript
critically: language and register, right night, real numbers, tools used rather than guessed,
phone length, padding or announcements, and whether memory and the plan were updated correctly.

1. **Scratch workspace outside the repository and not under `/tmp`**: `coach workspace init
   --workspace <dir>`, then the seed memory. Claude Code 2.1.327 does not load `CLAUDE.md` from a working directory under
   `/tmp` (verified), so a trial there runs without the brief.
2. **Seed the database** with the seed script and the agent's role; remove the rows afterwards
   with `coach plan delete` / `coach races delete`.
3. **Prompts as the bridge builds them**: call `thresy.bridge.prompts` (`chat_prompt`,
   `proactive_prompt` with `briefing_section` or `debrief_section`) from a small script.
4. **The bridge's environment** for the agent: start `coach runner run - --cwd <workspace> --json`
   from a clean environment (`env -i` with `HOME`, `USER`, `PATH` including the `coach` binary,
   `LANG`, `TMPDIR`), with `COACH_CLAUDE_BIN` set and the agent's variables in
   `COACH_CLAUDE_ENV`: `COACH_DATABASE_URL` (the `coach_agent` URL), `COACH_DATABASE_URL_RO`,
   `COACH_DATA_DIR`, `COACH_WORKSPACE_DIR`, `COACH_TZ` and `TZ`, `COACH_LANGUAGE`, `COACH_NAME`,
   `COACH_RUN_ID`, `COACH_HOME_LOCATION`, `COACH_ATHLETE_SEX` if set, `COACH_SPORTS` and `COACH_DEBRIEF_SPORTS` (`run` by default), `COACH_CYCLE_TRACKING` and `COACH_LIFESTYLE_TRACKING` (`true` or `false`). Do not run it from inside another Claude Code session
   without `env -i`: that session's `CLAUDE_*` variables would pass through.
5. **Read the transcript**: the runner's JSON lines give the final answer and cost; the harness's
   own transcript (for Claude Code `~/.claude/projects/<encoded cwd>/<session id>.jsonl`) shows
   every command and its output. To check what the harness loads without spending a model run,
   start it with an invalid `--model`: the request is refused before any inference, and the
   transcript still shows the attached instructions.
6. **Clean up**: database rows, the scratch workspace, and the harness's transcripts of the
   trial (they contain the athlete's data).

## Findings for the deployment

From six real runs with Claude Code 2.1.327 (Sonnet tier) against the dev database:

- **Workspace location:** `CLAUDE.md` is not loaded when the working directory is under `/tmp`.
  The workspace volume must be mounted elsewhere; `compose.yml` currently mounts it at
  `/workspace`, which is fine.
- **Harness memory:** in `-p` mode Claude Code's auto-memory was active and its system prompt
  told the model to keep a `MEMORY.md` under `~/.claude/projects/…`. The runner now switches it
  off on every run (docs/runners.md, "No memory of the harness's own").
- **The operator's own configuration leaks into local trials:** with the developer's `HOME`, the
  agent sees the developer's skills, MCP servers and account e-mail. The deployment's separate
  agent home avoids this.
- **The dev database lacked migration `0003_agent_requests`**, so `coach sync status` and
  `coach sync request` crashed with a traceback in the trials; the coach coped. They now say in
  one line that the database is not migrated and to run `coach db migrate`.
