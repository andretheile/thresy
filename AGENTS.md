# Thresy (developer guide for coding agents)

A self-hosted endurance coach for one athlete and their sports, running by default: Garmin data in Postgres, and a coding agent that answers chat messages. Read `docs/ARCHITECTURE.md` before changing anything; it is the contract between packages.

The coach's own instructions (its `AGENTS.md`, playbooks and memory skeleton) are the workspace template in `src/thresy/workspace/template/`, shipped as package data; this file is for developers.

## Rules

- This repository will be open source. Never commit anything specific to one athlete: names, places, coordinates, paces, heart-rate values, Garmin activity ids. `legacy/` and `private/` hold such data and are ignored by git. Fixtures in the repo must be synthetic.
- Nothing outside `src/thresy/runner/` may depend on a specific coding harness (Claude Code, Codex, Cursor).
- Code, comments and docs are in English. The coach's language is the `COACH_LANGUAGE` setting.
- Do not push to a remote or change the server unless the user asks.

## Commands

```sh
uv sync                                     # set up .venv (dev tools included)
uv sync --group legacy                      # plus pyarrow, only for the legacy parity tests
cp .env.example .env                        # local settings matching compose.dev.yml
docker compose -f compose.dev.yml up -d     # start the dev Postgres (127.0.0.1:55432)
docker compose -f compose.dev.yml down      # stop it (add -v to delete its data)
uv run coach db migrate                     # apply migrations/ (coach db status shows state)
uv run pytest                               # all tests; database tests skip if Postgres is down
COACH_LEGACY_DIR=./legacy uv run --group legacy pytest tests/legacy_parity   # parity with the old bot
uv run ruff check                           # lint
uv run ruff format                          # format (CI-style check: ruff format --check)
sh docker/isolation-test.sh                 # agent user switch on Linux, in a throwaway image
sh docker/backup-test.sh                    # backups with real pg_dump/pg_restore/age (needs the dev Postgres)
sh docker/scan.sh                           # known holes, secrets, Dockerfile mistakes (Trivy; needs Docker)
```

Tests create a fresh database per session on the dev Postgres and drop it afterwards
(override the server with `COACH_TEST_ADMIN_URL`). Do not build the app image locally; check
Compose files with `docker compose -f compose.yml config`.

CI (`.github/workflows/ci.yml`) runs these same commands on every push to `main` and every pull
request: lint and format check, `pytest` against the dev Postgres from `compose.dev.yml`, both
`docker/*-test.sh` scripts, and a build of `docker/Dockerfile` with `AGENT_CLI=none`. To
reproduce a CI failure, run the failing job's command locally.

Security checks (`.github/workflows/security.yml`) run beside it on pull requests and every
Monday: `docker/scan.sh` over the repository and over the built image, and pip-audit over
`uv.lock`. They are not required for a merge, because a hole that became known today is no fault
of today's change. Fix a finding with the smallest update that helps; one that is wrong or does
not matter here gets its own line in `.trivyignore.yaml` with the reason. Dependabot
(`.github/dependabot.yml`) proposes newer packages and actions once a week.
