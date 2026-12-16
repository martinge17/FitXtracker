# FitX Tracker

[![CI](https://github.com/martinge17/fitxtracker/actions/workflows/ci.yml/badge.svg)](https://github.com/martinge17/fitxtracker/actions/workflows/ci.yml)
[![Python 3.15](https://img.shields.io/badge/python-3.15-blue)](https://www.python.org/downloads/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

Local FastAPI proxy for utilization and check-in data from FitX studios
(see `gyms.json` for studio IDs). Requires Python 3.15.x and [uv](https://docs.astral.sh/uv/).

## Features

- `GET /studios/{id}/utilization/today` and `/historic/week`: live FitX utilization data for any studio.
- `GET /studios`: all FitX studios as name/ID pairs (snapshot committed as `gyms.json`).
- `GET /checkin/history?from=&to=`: the account's check-in history; `/checkin/history/earliest-date` gives the oldest accepted `from` date (searching earlier makes FitX return an internal error).
- Automatic FitX login via FITX_USERNAME/FITX_PASSWORD with session renewal through the `SESSION` cookie, or a manually supplied FITX_SESSION cookie.
- Distroless, non-root container image (~20 MB compressed) with locked dependencies (`uv.lock`), published to GHCR and scanned with Trivy in CI.

## Run

```sh
uv sync
read -r -p 'FitX email: ' FITX_USERNAME
read -rs -p 'FitX password: ' FITX_PASSWORD
export FITX_USERNAME FITX_PASSWORD
uv run fitxtracker
```

Interactive API documentation: **[http://127.0.0.1:8000/docs](http://127.0.0.1:8000/docs)**.

| Endpoint | Purpose |
|---|---|
| `GET /health` | Liveness; never contacts FitX |
| `GET /studios` | All studios as name/ID pairs (refresh `gyms.json` with: `curl -s http://127.0.0.1:8000/studios > gyms.json`) |
| `GET /studios/{id}/utilization/today` | Today's hourly slots; `current` marks the current one |
| `GET /studios/{id}/utilization/historic/week` | Past week's utilization per weekday |
| `GET /checkin/history?from=&to=` | Check-in sessions for a date range (fields `date`, `checkinTime`, `checkoutTime`, `studioName`) |
| `GET /checkin/history/earliest-date` | Oldest accepted `from` date |

```sh
curl http://127.0.0.1:8000/studios/1524514070/utilization/today
curl 'http://127.0.0.1:8000/checkin/history?from=2024-12-11&to=2026-12-11'
```

Every request fetches fresh upstream data with a 15-second HTTP timeout. The API
preserves the FitX JSON fields and timestamp strings, including the
`[Europe/Berlin]` suffix. Today's response is a list of hourly slots; historic
week data is a `days` object mapping weekday names to lists of hourly slots.
These are FitX's reported percentages, not independently measured live headcounts.

A non-numeric studio ID in the path is rejected with **422**. `from`/`to` are
validated as dates and `to` must not be before `from` (**422**); keep `from` >=
the earliest date from `/checkin/history/earliest-date`.

Example of a single hourly slot:

```json
{
  "startTime": "2026-12-11T11:00:00.000+01:00[Europe/Berlin]",
  "endTime": "2026-12-11T12:00:00.000+01:00[Europe/Berlin]",
  "percentage": 22,
  "current": true
}
```

The `current` field marks the current timeslot: past timeslots show the real
occupation data, future timeslots default to 5%.

## Docker

The preferred method for running the API is Docker:

```sh
git clone https://github.com/martinge17/fitxtracker
cd fitxtracker
mv .example.env .env
# Edit .env to add your FitX credentials/cookie
docker compose up -d
```

For one-off runs with a locally built image, set and export the credentials, then:

```sh
docker build -t fitxtracker .
docker run -d --name fitxtracker \
  -p 127.0.0.1:8000:8000 \
  -e FITX_USERNAME -e FITX_PASSWORD \
  fitxtracker
```

The image is distroless and runs as non-root (~20 MB compressed), with a
`/health` container check (`docker inspect --format '{{.State.Health.Status}}' fitxtracker`;
logs via `docker logs`). With Podman, build using
`podman build --format docker -t fitxtracker .` to preserve the `HEALTHCHECK` metadata.

Every credential variable also accepts a `_FILE` variant (`FITX_USERNAME_FILE`,
`FITX_PASSWORD_FILE`, `FITX_SESSION_FILE`) pointing at a file whose content wins
over the plain env var; mount secrets under `/run/secrets` in Compose. An
unreadable file is rejected with **503**.

## Authentication

The first utilization request logs in via FitX's `POST /login`, sending HTTP
Basic authentication and a JSON username/password body; the returned `SESSION`
cookie is kept in memory and reused across routes. If a request returns **401**,
**403**, or a redirect, the server logs in again and retries once; redirects are
never followed. A manually configured `FITX_SESSION` cookie is tried first; if
both cookie and credentials are set, credentials allow renewal. Without
credentials, an expired cookie must be replaced manually. Restart after changing
environment values. Logs never include credentials, cookies, auth headers, or
upstream bodies.

## Bruno

Open the `bruno/` directory as a collection in Bruno and select the **Local**
environment. Its `baseUrl` defaults to `http://127.0.0.1:8080` (Compose port
mapping); use `http://127.0.0.1:8000` when running with `uv run`. Supply
credentials to the server, not Bruno. Keep the collection in sync when API
endpoints change.

## Errors

| Status | Cause |
|---|---|
| **422** | Invalid path/query parameter (e.g. non-numeric studio ID) |
| **503** | No session or complete credentials configured, invalid characters in a manually supplied cookie, or an unreadable `*_FILE` secret |
| **502** | FitX rejected the session/credentials, login returned no valid session cookie, FitX returned an error or invalid data, or could not be reached (upstream bodies are not exposed) |
| **504** | FitX timed out |

The local API has no authentication of its own; keep it bound to loopback for
local use.

## CI and images

CI runs Ruff, the locked unit-test environment, and Trivy source/image scans on
every push and pull request. Pushes to `main` and `v*` release tags also publish
a multi-arch (**linux/amd64, linux/arm64**) image to `ghcr.io/martinge17/fitxtracker`.
A self-hosted [Renovate workflow](.github/workflows/renovate.yml) (config in [renovate.jsonc](renovate.jsonc)) keeps dependencies, actions, and base images current — Python stays pinned to 3.15.x.

## Security

Report vulnerabilities privately via [GitHub Security Advisories](https://github.com/martinge17/fitxtracker/security/advisories/new) — see [SECURITY.md](SECURITY.md). Never commit credentials, session cookies, or HAR captures.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md).

## License

[MIT](LICENSE) © 2026 martinge17.
