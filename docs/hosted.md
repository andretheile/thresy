# Inside a host

Thresy's own deployment is a set of containers with a bridge, a chat and an agent
(docs/deploy.md). It also runs inside a **host**: a program that installs the package `thresy`,
keeps a database for it and has an assistant of its own. There the host does what the bridge does
elsewhere, and Thresy is a set of commands. The code that reads `contract.toml` is the host's;
this page says what the commands need and what they do there.

A host runs them in two ways, and everything below follows from the difference:

| | **Scripts** (a refresh every few minutes, a job) | **Commands of the assistant** |
|---|---|---|
| Database | the role that owns the schema: read and write | a role that may only read, in a read-only session |
| Network | the hosts that were agreed, through `HTTPS_PROXY` | none |
| Settings (`COACH_*`) | those `contract.toml` declares, and what the script sets itself | none |
| Secrets | those the script was given | none |
| Files | the host's file space | an empty folder, gone after the call |
| Time | about 60 seconds (jobs longer) | 60 seconds |

Install `thresy[analysis]` (`[package].extra` in `contract.toml`). Without the extra everything
but `coach analysis` works, and `coach analysis` exits 1 and names the extra; `coach --help` marks
what is not installed.

## What the environment has to hold

A command needs a database and nothing else:

- **Database**: `COACH_DATABASE_URL`, or libpq's own variables when it is not set: `PGHOST` (a host
  or a socket folder) or `PGSERVICE`, with `PGDATABASE`, `PGUSER`, ... An explicit URL wins. The
  schema comes from `PGOPTIONS` (`-c search_path=<schema>`) or `COACH_DATABASE_SCHEMA`. The
  read-only commands (`coach sql`, `coach schema`) use the same variables, but only while
  `COACH_DATABASE_URL` is unset too: where the roles are configured by URL, a missing
  `COACH_DATABASE_URL_RO` is an error, never a silent change of role. The bridge, the dashboard
  and the backup belong to Thresy's own deployment and always want their URLs.
- **Time zone and language**: `COACH_TZ` and `COACH_LANGUAGE`; where they are not set,
  `BOARD_TIME_ZONE` and `BOARD_LANGUAGE`; else UTC and `en`. The time zone decides what "today" and
  "last night" are, so a host should pass one of the two to every command.
- **`COACH_NO_DOTENV=1`** keeps commands from reading a `.env` file in the working directory.

`coach db migrate` creates and updates the tables, as the plain owner of one schema; run it after
each update of the package.

## What the assistant can read

`[[assistant.commands]]` in `contract.toml` lists the commands: `coach analysis` with all its
evaluations, the plan, races, sessions logged by hand, thresholds, the cycle and the lifestyle
log, hangboards, the state of the sync, and `coach schema`. Each explains itself with `--help` and
prints JSON with `--json`. `coach analysis catalog` says which evaluation answers which question.

None of them writes: a role with SELECT and a read-only session are enough, and where a command
could write (`coach hangboard plan --save`, `coach analysis segments import`), the database
refuses. `coach sql` is not on the list, because a host does not let an assistant hand a query to
a command; a host with a read-only query tool of its own can use the tables and views listed in
`contract.toml`.

Because the host passes no settings to these commands:

- `coach athlete cycle show`, `coach athlete log show`, `coach analysis cycle` and `coach analysis
  lifestyle` say that tracking is off, also when the athlete opted in and the scripts have the
  setting. What was logged is in the tables `cycle_log` and `lifestyle_log`.
- `COACH_ATHLETE_SEX` is at its default, so `coach analysis effort` weighs for a man unless the
  assistant adds `--sex f`. `COACH_SPORTS` has no effect on these commands (`--sport` names a
  sport); which sports to coach has to be in what the assistant is told.

## Changes: `coach apply`

The assistant cannot write, and a script can. So the assistant writes down which commands it
wants, in the data of the tile or wherever the host lets both sides read and write, and the script
hands the list to `coach apply`:

```json
{
  "changes": [
    {"id": "c-1", "do": ["manual", "add", "climb", "90min", "--kind", "bouldering", "--date", "2030-03-04"]},
    {"id": "c-2", "do": ["plan", "skip", "12", "--note", "a cold"]}
  ]
}
```

`do` holds the words of one `coach` command, exactly as its `--help` describes them. The command
runs in the same process with its own checks and defaults; there is no shell. Only commands that
change the athlete's own records run: `plan`, `races`, `manual`, `athlete thresholds`, `athlete
cycle`, `athlete log` and `hangboard`, each without its reading commands (`coach apply --help` has
the list). Everything else is refused.

With `--json` the answer is one object, with one result per entry in the same order:

```json
{
  "results": [
    {"id": "c-1", "status": "done", "exit_code": 0, "output": "stored: #7 ..."},
    {"id": "c-2", "status": "failed", "exit_code": 1, "output": "error: there is no planned workout #12 (see coach plan show)"}
  ],
  "error": null
}
```

| Status | Meaning | The entry |
|---|---|---|
| `done` | ran, exit code 0 | drop it |
| `failed` | ran and was refused by the command itself: `output` says why | drop it; a corrected wish needs a new id |
| `already` | this id ran before; `outcome` (`done` or `failed`), `exit_code` and `output` are those of then | drop it |
| `refused` | not run: not an allowed command, not the form, or an id used for a different command | drop it |
| `unknown` | started by a call that died, or the connection broke: it may have taken effect or not, and is never run again | drop it; look at the records |
| `waiting` | not started: no time left, more than 50 changes in one list, the database failed or another `coach apply` is at work | **keep it** |

So: keep the `waiting` entries, drop the rest. An id is applied at most once over any number of
calls, so a list handed over twice does no harm. Exit codes: 0 the list was worked through,
whatever became of each change; 1 a database error; 2 the input is not the documented form; 5
another `coach apply` is at work. `--budget-s 45` starts no change when less than 5 seconds are
left. That is for a script that does nothing else in its 60 seconds: where the sync runs in the
same script, apply the changes first and with a smaller budget (`--budget-s 15` beside a sync of
25), or give them a script of their own.

What a refresh script does with it:

```python
import json
import subprocess


def apply_changes(data: dict) -> None:
    """``data["changes"]``: what the assistant wrote down; ``data["applied"]``: what became of it."""
    changes = data.get("changes") or []
    if not changes:
        return
    run = subprocess.run(
        ["coach", "apply", "--budget-s", "45", "--json"],
        input=json.dumps({"changes": changes}),
        capture_output=True,
        text=True,
    )
    results = json.loads(run.stdout)["results"]
    if len(results) != len(changes):
        raise RuntimeError(run.stdout)  # the list itself was not accepted: leave it as it is
    pairs = list(zip(changes, results, strict=True))
    data["changes"] = [change for change, result in pairs if result["status"] == "waiting"]
    finished = [result for _, result in pairs if result["status"] != "waiting"]
    data["applied"] = (data.get("applied", []) + finished)[-20:]
```

When the assistant may write while the script runs, read the list again before saving and remove
the finished entries by their id instead of replacing it.

Tell the assistant, in whatever the host gives it to read:

- an id is new for every wish, also for a second try (a date and a counter will do);
- dates are written out (`2030-03-04`): `today` and `yesterday` mean the day the list is applied;
- the change is done when its id appears with `done`, not when it was written down;
- what `output` says about a `failed` or `refused` change is meant for it: correct it and ask again.

The opt-ins hold here too. With `COACH_CYCLE_TRACKING` or `COACH_LIFESTYLE_TRACKING` off for the
script, changes to these logs are `refused` and nothing is stored.

What was applied stays in the table `applied_changes`, with the athlete's own words in `command`
and `output`, entries of the cycle and lifestyle log included. To remove old entries:

```sql
DELETE FROM applied_changes WHERE finished_at < now() - interval '90 days';
```

Their ids can then be used again, so do it only for entries that are in no list any more.

## When to brief

Nothing in a host raises the events that start the bridge's morning briefing and debriefs. The
sync says enough to do it: `coach sync once --budget-s 25 --json` prints

```json
{"ok": true, "result": {"new_activities": [1001], "sleep_synced": true, "wake_date": "2030-03-04"}}
```

(and more fields).

- **Morning**: `sleep_synced` says that the night to `wake_date` is in the database. It stays true
  for the rest of the day, so remember the last `wake_date` that was briefed and start one when it
  changes.
- **After a session**: `new_activities` lists the activities this pass stored, and no later pass
  lists them again. Keep them until the debrief ran; when a run may be lost in between, compare the
  ids in the view `training_log` with the last one that was debriefed.

After a long gap a pass can bring several activities at once: debrief the newest, or only those of
the last day.

## Routes

`coach route plan` needs the network, so the assistant cannot run it, and it is not a change to
the athlete's records, so `coach apply` refuses it. A script can run it, in the same way as
changes: the assistant writes the wish down (start, distance, via points), the script runs the
command and keeps the files in the host's file space, and the assistant sends the GPX file.

- **Install** `thresy[analysis,tools]`. Without the extra `tools`, `coach route` and `coach
  weather` exit 1 and name it.
- **Secret**: `COACH_ROUTE_API_KEY`, a free openrouteservice key (docs/routes.md, "A free
  openrouteservice key").
- **Hosts** to agree to, over HTTPS; they are not in `[network].hosts` of the contract, because the
  sync does not use them:

  | Host | For |
  |---|---|
  | `api.heigit.org` | the hosted openrouteservice; not needed with a service of your own in `COACH_ROUTE_URL` |
  | `tile.openstreetmap.org` | the map behind the pictures, only with `--plot`; `COACH_ROUTE_TILE_URL=none` goes without |
  | `geocoding-api.open-meteo.com` | only when a start or an end is given as the name of a place |

- **Folders**: `COACH_WORKSPACE_DIR` is where the files go (`out/` below it is created), and
  `COACH_ROUTE_TILE_CACHE_DIR` where map tiles are kept between calls, as the tile server's policy
  asks. Set both to folders that stay; the command writes nothing into the working directory. Each
  candidate in the `--json` answer has the path of its GPX file in `file`.
- **Time**: one call sends at most 10 routing requests, each with a limit of 30 seconds, and with
  `--plot` up to 16 tiles. That usually fits into a script's 60 seconds, but a slow service can
  exceed it: run one wish per script run, or use a job that may take longer. Nothing is stored in
  the database, so a run that was cut off can simply be repeated; the same wish writes the same
  file names.

What leaves the machine is listed in docs/routes.md: above all the start, which is often the
athlete's home. `coach weather` works the same way (`api.open-meteo.com`, and the geocoder above
for the name of a place; no key).

## What is not available

- In the assistant's commands: weather and route planning (no network; see above for scripts), and
  files: `--plot` writes its picture into the folder that is emptied after the call.
- `coach send` and `coach chat` belong to the bridge's chat, `coach bridge`, `coach web`, `coach
  backup`, `coach workspace` and `coach runner` to Thresy's own deployment. A host has its own ways
  to talk to the athlete, to back up its database and to instruct its assistant; the coach's
  playbooks in `src/thresy/workspace/template/` can serve as a source for the latter.
