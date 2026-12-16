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

   From 15 dates on it also prints the `run_backfill.py` command (runbook §4): the same jobs and DQ gates in one Spark session, about 2 h for the 200 days instead of days in Airflow. The runner loads into its own folder, never Airflow's `lakehouse/`: pass `--lakehouse-root` (a path inside the container), or fill in the `<folder>` the command shows. The holdout goes into the same folder as the dates before it. For the 14- and 200-day windows it prints the `check_sanity_counts.py` command that checks the result: for the runner's folder, or for Airflow's `lakehouse/` on short ranges. It also notes the steps the DAG does not do: churn wave 2 (`--cutoff-wave 2`, once 2026-05-28 is loaded), the holdout's `--ignore-first-depends-on-past` and its evaluation snapshot.

   If the estimate does not fit your deadline, decide before you start (checklist §2): use the runner for the long range and Airflow for a few dates as evidence, or speed up each date.

3. **Run one chunk at a time** from the project root, then **check it** (reads Airflow, changes nothing):

   ```bash
   python /path/to/plugins/dq-and-airflow-ops/skills/airflow-backfill-planner/scripts/check_dag_runs.py --start 2026-01-01 --end 2026-01-14
   ```

   It lists the successful, failed, running and missing dates, and prints the commands that finish the range, in date order, with `--reset-dagruns -y` and an estimate of the hours (`--minutes-per-date`). A failed or missing weekday is re-run with the finished weekend days right after it, even past `--end`, because those forward-filled its `fx_rates`; everything else (SCD2, Gold) is rebuilt from all dates on every run. While dates are running or queued it only tells you to wait. It sees only Airflow runs: dates loaded with a range runner show as missing, so check those with counts and `dq_audit_results` instead (checklist §2). Exit status `1` while anything is left.

   **After a failed date** the backfill stops, and the next date's `dq_silver_gate` waits for it (`depends_on_past`), so nothing runs on top of a gap. Read the failed task's log and fix the cause: a DQ failure fails again on the same data, and each job retries only once. Then run the printed command. `--rerun-failed-tasks` instead of `--reset-dagruns -y` repeats only the failed tasks of a date; use it when no finished date has to be redone. Never use `--continue-on-failures`.

4. **Verify the result** (checklist §3): row counts against `docs/SANITY_CHECKS.md`, no `FAIL` in `dq_audit_results` for the range, and one re-run of a finished date that changes nothing.

5. **Record it** in `docs/runbook.md`: the commands you ran, minutes per date and total time, and anything you re-ran.

## Scope

Planning and checking only: the scripts never trigger, clear or pause a DAG run. They use only the Python standard library; `check_dag_runs.py` asks Airflow through `docker compose exec` (or reads a saved `--runs-json` file).

## References & Scripts

- Planner: [plan_backfill.py](./scripts/plan_backfill.py)
- Run checker: [check_dag_runs.py](./scripts/check_dag_runs.py)
- Before, during and after a backfill: [backfill-checklist.md](./references/backfill-checklist.md)
