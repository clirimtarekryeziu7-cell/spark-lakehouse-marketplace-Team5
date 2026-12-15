---
name: airflow-backfill-planner
description: >-
  Plans and checks Airflow backfills of the medallion DAG in a
  spark-lakehouse-starter checkout: counts weekday fx_rates and survey-wave
  dates, estimates run time, prints chunked `airflow dags backfill` commands,
  and reports which dates succeeded, failed or are missing with the exact
  re-run commands. Use before and during the 14-day, 200-day or holdout
  backfill, when a backfill stops part-way, or when re-running a date.
---

# Airflow Backfill Planner

A backfill runs the DAG once per date, one date after another. On a laptop that is slow (one Spark job per task), so a long range needs a plan: how long it takes, in which chunks to run it, how to resume after a failure, and how to prove nothing was duplicated.

## Workflow

1. **Check the DAG is ready** with [the backfill checklist](./references/backfill-checklist.md) §1: every task takes `{{ ds }}`, the DAG is paused, and one run and one Spark job run at a time.

2. **Measure one date, then plan.** Run one date and note its minutes. Then plan the range with that number (no Airflow calls):

   ```bash
   python /path/to/plugins/dq-and-airflow-ops/skills/airflow-backfill-planner/scripts/plan_backfill.py --window dev --minutes-per-date 30
   ```

   It prints the dates, weekday `fx_rates` and survey-wave days in the range, the estimated hours, and one `airflow dags backfill` command per chunk (`--chunk-days`, default 7). Use `--window slice|dev|holdout`, or `--start` / `--end`.

   If the estimate does not fit your deadline, decide before you start (checklist §2): run a shorter range through Airflow and the rest another way, or speed up each date.

3. **Run one chunk at a time** from the project root, then **check it** (reads Airflow, changes nothing):

   ```bash
   python /path/to/plugins/dq-and-airflow-ops/skills/airflow-backfill-planner/scripts/check_dag_runs.py --start 2026-01-01 --end 2026-01-14
   ```

   It lists the successful, failed, running and missing dates, and prints one command that finishes the range: it re-runs everything from the first failed or missing date to the end, in date order, with `--reset-dagruns -y`. Finished dates after a problem are redone too, because later dates depend on earlier ones (weekend FX is forward-filled from Friday). It names those dates; while dates are still running it only tells you to wait. Exit status `1` while anything is left.

4. **Verify the result** (checklist §3): row counts against `docs/SANITY_CHECKS.md`, no `FAIL` in `dq_audit_results` for the range, and one re-run of a finished date that changes nothing.

5. **Record it** in `docs/runbook.md`: the commands you ran, minutes per date and total time, and anything you re-ran.

## Scope

Planning and checking only: the scripts never trigger, clear or pause a DAG run. They use only the Python standard library; `check_dag_runs.py` asks Airflow through `docker compose exec` (or reads a saved `--runs-json` file).

## References & Scripts

- Planner: [plan_backfill.py](./scripts/plan_backfill.py)
- Run checker: [check_dag_runs.py](./scripts/check_dag_runs.py)
- Before, during and after a backfill: [backfill-checklist.md](./references/backfill-checklist.md)
