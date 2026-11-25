---
name: stack-doctor
description: >-
  Diagnoses local spark-lakehouse-starter environment health, including project
  layout, .env R2 configuration presence (without exposing secrets), landing zone
  datasets, Docker Compose services, and reference clients unit tests. Use when
  setting up the stack, debugging container or data issues, or verifying environment readiness.
---

# Stack Doctor

Run automated diagnostics against a `spark-lakehouse-starter` checkout to verify prerequisites before running Medallion pipelines.

## Diagnostic Workflow

1. **Run the fast local environment check** from the `spark-lakehouse-starter` root directory:

   ```bash
   python /path/to/plugins/lakehouse-dev-ops/skills/stack-doctor/scripts/check_stack.py --project-root .
   ```

   *(If `python` is not on `PATH`, use `uv run --no-project python ...`.)*

   Useful flags:
   - `--skip-docker` — check project files, `.env`, and `./data/landing` without requiring Docker Desktop.
   - `--verify-checksums` — invoke `scripts/download_data.py --verify-only` in addition to folder checks.
   - `--run-tests` — run `docker compose run --rm spark-master pytest -v tests/test_clients_pipeline.py`.
   - `--json` — emit structured JSON diagnostics for automation or CI triage.

2. **Review any `WARN` or `FAIL` checks** against [the stack reference checklist](./references/stack-checklist.md):
   - **Missing `.env` or `R2_*` keys:** Copy `.env.example` to `.env` and ask the user to populate instructor credentials directly in `.env`. Never print secret values.
   - **Missing landing datasets:** Instruct the user to run `./scripts/download_data.sh` (macOS/Linux/Git Bash) or `.\scripts\download_data.ps1` (Windows PowerShell), then re-run with `--verify-checksums`.
   - **Stopped or unhealthy containers:** Run `docker compose up -d --build` (add `--profile minio` if S3/MinIO is needed) and check service logs via `docker compose logs <service>`.

3. **Verify the reference baseline** by running with `--run-tests` and confirming all reference `clients` tests pass inside `spark-master`.

## References & Scripts

- Diagnostic script: [check_stack.py](./scripts/check_stack.py)
- Service URLs, landing folders & remediation notes: [stack-checklist.md](./references/stack-checklist.md)
