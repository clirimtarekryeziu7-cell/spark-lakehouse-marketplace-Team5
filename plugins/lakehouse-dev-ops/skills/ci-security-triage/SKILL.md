---
name: ci-security-triage
description: >-
  TODO scaffold for triaging CI and security scan failures locally in
  spark-lakehouse-starter, including Ruff, uv lock, pytest, Gitleaks, Semgrep,
  and Trivy. Use when reproducing failing CI jobs or preparing clean pull requests.
---

# CI & Security Triage (`TODO` Student Scaffold)

> **Student Exercise (`TODO`):** Extend this skill into your own repeatable pre-push CI and security triage runbook matching `.github/workflows/ci.yml` in `spark-lakehouse-starter`.

## Starter Triage Checklist

When a GitHub Actions CI job fails (or before pushing to `main`/`develop`), inspect and reproduce the relevant job locally:

1. **`lint-and-uv`**
   - [ ] Check `uv.lock` consistency: `uv lock --check`
   - [ ] Check lint & formatting: `uv run ruff check .` and `uv run ruff format --check .`
   - [ ] Check shell script & Compose config: `bash -n scripts/download_data.sh` and `docker compose config --quiet`

2. **`unit-tests`**
   - [ ] Run PySpark and downloader tests inside Docker on Windows: `docker compose run --rm spark-master pytest -v`
   - [ ] *(TODO)* Document common JVM / Delta / fixture errors you encounter and how to isolate a failing test (`-k <pattern>`).

3. **`gitleaks` (Secrets)**
   - [ ] Verify `.env`, `./data/`, `./lakehouse/`, and `./logs/` were never staged or committed in Git history.
   - [ ] Review `.gitleaks.toml` before adding any test fixture strings.

4. **`semgrep` & `trivy` (SAST & Containers)**
   - [ ] *(TODO)* Add instructions for resolving `p/python`, `p/dockerfile`, `p/docker-compose`, or Trivy `CRITICAL,HIGH` findings without disabling legitimate security rules.
   - [ ] *(TODO)* Add a `scripts/` helper or `references/` lookup table for the recurring CI issues in your team's workflow.
