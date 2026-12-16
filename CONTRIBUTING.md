# Contributing

## Setup

Requires Python 3.15.x and [uv](https://docs.astral.sh/uv/):

```sh
uv sync
uv run fitxtracker   # set FITX_USERNAME/FITX_PASSWORD (or FITX_SESSION) to run against the real API
```

## Checks

```sh
uv run ruff check .
uv run python -m unittest discover -s tests -v
```

Tests mock all FitX HTTP traffic; they need no credentials or network access.

## Rules

- Keep the Bruno collection in `bruno/` in sync when API endpoints change.
- Dependencies are pinned in `pyproject.toml`; update `uv.lock` with `uv lock`.
  Renovate does this automatically in dependency PRs — do not hand-edit the lock.
- Python stays on 3.15.x: `.python-version`, `requires-python`, and `uv.lock` are
  pinned to 3.15.x by the Renovate config.
- Never commit credentials, session cookies, or HAR captures.

## Pull requests

- One change per PR, with a test covering new behavior.
- Follow the PR template checklist (Ruff, unit tests, Bruno sync, lockfile,
  no credentials); CI must pass, including the Trivy scans.

## CI, images, and Renovate (maintainers)

- Enable Actions "Read and write permissions" in the repository settings so the
  workflow can push to GHCR using the built-in `GITHUB_TOKEN` (`packages: write`);
  no other secrets are needed.
- Pushes to `main` publish `edge` and `sha-<12-char-commit>` tags. Release tags
  must use `vMAJOR.MINOR.PATCH` and publish the SHA, full version, major/minor,
  major, and `latest` tags. PRs and manual runs only build and scan.
- Renovate runs self-hosted from `.github/workflows/renovate.yml` (weekly schedule
  plus manual `workflow_dispatch`) using a fine-grained PAT limited to this repository with only Contents (write) and Pull requests (write) permissions, stored as
  the `RENOVATE_TOKEN` repository secret; PRs opened by a PAT trigger CI. It reads
  `renovate.jsonc`: dependency PRs update `pyproject.toml` and regenerate `uv.lock`
  in the same PR (`postUpdateOptions: ["uvLock"]`); the `uv` manager is disabled to
  avoid duplicate PRs. Python (`.python-version`, `requires-python`, `uv.lock`)
  stays pinned to 3.15.x via `allowedVersions`; the `3.15-slim-trixie` /
  `base-debian13` base-image tags keep digest updates on Python 3.15 / Debian 13.
- Trivy runs via the SHA-pinned `aquasecurity/trivy-action` in
  `.github/workflows/ci.yml`. FitX credentials are never needed in CI.
