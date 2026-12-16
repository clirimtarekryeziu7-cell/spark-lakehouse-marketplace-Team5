# Backfill Checklist

Date windows (from `docs/SANITY_CHECKS.md`):

| Window | Dates | Days | `fx_rates` weekdays | Survey days |
| :--- | :--- | ---: | ---: | ---: |
| 14-day slice | 2026-01-01 – 2026-01-14 | 14 | 10 | 6 |
| 200-day dev | 2026-01-01 – 2026-07-19 | 200 | 142 | 16 |
| Holdout | 2026-07-20 – 2026-09-27 | 70 | 50 | 0 |

Survey waves: 2026-01-09 – 01-16 and 2026-02-20 – 02-27.

## 1. Before you start

- [ ] Every task passes the logical date (`--batch-date "{{ ds }}"`), and every Silver and Gold job also the run id (`--run-id "{{ run_id }}"`; Bronze ingest takes none). No task uses today's date.
- [ ] `sense_landing_files` does not wait for `fx_rates` on weekends or for `employee_surveys` outside the waves.
- [ ] The DAG is **paused**. `airflow dags backfill` works while paused; unpausing starts a run for today's date, which has no landing files.
- [ ] Jobs that rebuild from all dates (SCD2, Gold marts) and the shared `dq_audit_results` table cannot take two writers: one run at a time (`max_active_runs=1`) and, on one laptop, one Spark job at a time (`max_active_tasks=1`).
- [ ] Each task has a timeout and **one** retry, only for Spark or network hiccups: a failed DQ check fails again on the same data.
- [ ] `dq_silver_gate` has `depends_on_past=True`: a date's Gold waits until the date before it passed the Silver gate, so Gold (rebuilt from all of Silver) never quietly misses a failed date. Run dates in order; a backfill does.
- [ ] Landing files are present for the whole range (the course download script verifies them).
- [ ] Docker has enough memory (8 GB or more) and the laptop will not sleep during the run.

## 2. Plan the range

- [ ] Time one date and run `plan_backfill.py` with that number. Write the estimate down.
- [ ] Measured on this project: **24–36 min per date** in Airflow on Jan 8–10 (most of it starting Spark once per task), but **3 h 50 min** for Jul 19 on the full 200 days on Windows (Delta files read through the Docker folder). With `run_backfill.py`, one Spark session for all dates: 36 s per date on a MacBook Air M4 (200 days in about 2 h), 3–6 min per date on a 4-core laptop.
- [ ] More than about 14 dates: load them with `run_backfill.py` (runbook §4, `plan_backfill.py` prints the command), check with `scripts/check_sanity_counts.py`, and run a few dates through Airflow as evidence.
- [ ] Manual steps the DAG does not do: churn wave 2 (`build_employee_churn_features.py --cutoff-wave 2`, once 2026-05-28 is loaded) and, after the holdout, the evaluation snapshot (`--batch-date 2026-09-27 --cutoff-date 2026-07-20 --label-days 70`).
- [ ] Holdout: if the latest Airflow run before 2026-07-20 did not succeed, the first holdout date waits forever. Check `list-runs` and add `--ignore-first-depends-on-past` (`-I`) to the first holdout backfill.
- [ ] If the estimate is longer than you have, choose before starting:
  - run the range in chunks over several sessions (the checker shows where to resume), or
  - run a shorter range through Airflow as proof that the DAG works, and the rest with the jobs' own range runners, recording which way each date ran, or
  - make each date faster (fewer `spark-submit` start-ups, e.g. one range job per layer), and measure again.
- [ ] The holdout runs **on top of** the finished 200 days, never in an empty lakehouse.
- [ ] Dates loaded **outside Airflow** (a range runner such as `run_backfill.py`) are not Airflow runs: `check_dag_runs.py` shows them as missing, and `dq_silver_gate` does not wait for them. Check those dates with row counts and `dq_audit_results` (§3) instead, and use `check_dag_runs.py` only for the range you ran through Airflow.

## 3. After each chunk

- [ ] `check_dag_runs.py` shows every date in the chunk as success.
- [ ] Failed date: read the failed task's log first. A DQ gate failure is a data problem, not a hiccup: fix it, then run the command `check_dag_runs.py` prints. It re-runs the failed date and the finished weekend days right after it (they forward-filled its FX rates), with `--reset-dagruns -y`. To repeat only the failed tasks of one date, use `--rerun-failed-tasks`. Never `--continue-on-failures`.
- [ ] A date stays queued: an earlier date failed, and its `dq_silver_gate` blocks the next ones. List them with `airflow dags list-runs -d medallion_daily_pipeline --state failed`.
- [ ] Row counts match `docs/SANITY_CHECKS.md` for the dates done so far (Bronze totals, Silver counts per domain).
- [ ] `dq_audit_results` has results for every table and date in the chunk, and no `FAIL`.
- [ ] Re-run one finished date. Every table and `dq_audit_results` keep the same counts (idempotency).

## 4. Common problems

| Symptom | Usual cause | Fix |
| :--- | :--- | :--- |
| Run waits 10 minutes, then fails at `sense_landing_files` | No landing files for that date (often: the DAG was unpaused) | Pause the DAG; backfill only dates you have files for |
| Two dates fail together with a Delta write conflict | Two runs or two jobs wrote one table at once | Set `max_active_runs=1` / `max_active_tasks=1`, re-run both dates |
| Backfill "skips" a date that failed before | The run already exists | Add `--reset-dagruns -y` (whole date) or `--rerun-failed-tasks` (only failed tasks) |
| Every date after a failure waits forever | `dq_silver_gate` waits for the previous date (`depends_on_past`) | Fix and re-run the failed date first |
| Counts grow after a re-run | A job appends instead of replacing its date | Fix the job to replace its `_batch_date` (or rebuild), then re-run |
| A Spark task hangs with no progress | The worker's cores are taken by another job | One Spark job at a time; check the Spark UI |
