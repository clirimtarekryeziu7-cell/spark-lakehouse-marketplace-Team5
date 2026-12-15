# Backfill Checklist

Date windows (from `docs/SANITY_CHECKS.md`):

| Window | Dates | Days | `fx_rates` weekdays | Survey days |
| :--- | :--- | ---: | ---: | ---: |
| 14-day slice | 2026-01-01 – 2026-01-14 | 14 | 10 | 6 |
| 200-day dev | 2026-01-01 – 2026-07-19 | 200 | 142 | 16 |
| Holdout | 2026-07-20 – 2026-09-27 | 70 | 50 | 0 |

Survey waves: 2026-01-09 – 01-16 and 2026-02-20 – 02-27.

## 1. Before you start

- [ ] Every task passes the logical date (`--batch-date "{{ ds }}"`) and the run id to DQ jobs (`--run-id "{{ run_id }}"`). No task uses today's date.
- [ ] `sense_landing_files` does not wait for `fx_rates` on weekends or for `employee_surveys` outside the waves.
- [ ] The DAG is **paused**. `airflow dags backfill` works while paused; unpausing starts a run for today's date, which has no landing files.
- [ ] Jobs that rebuild from all dates (SCD2, Gold marts) and the shared `dq_audit_results` table cannot take two writers: one run at a time (`max_active_runs=1`) and, on one laptop, one Spark job at a time (`max_active_tasks=1`).
- [ ] Each task has a timeout and retries for Spark or network hiccups; a DQ gate retries at most once (a failed check fails again on the same data).
- [ ] Landing files are present for the whole range (the course download script verifies them).
- [ ] Docker has enough memory (8 GB or more) and the laptop will not sleep during the run.

## 2. Plan the range

- [ ] Time one date and run `plan_backfill.py` with that number. Write the estimate down.
- [ ] If the estimate is longer than you have, choose before starting:
  - run the range in chunks over several sessions (the checker shows where to resume), or
  - run a shorter range through Airflow as proof that the DAG works, and the rest with the jobs' own range runners, recording which way each date ran, or
  - make each date faster (fewer `spark-submit` start-ups, e.g. one range job per layer), and measure again.
- [ ] The holdout runs **on top of** the finished 200 days, never in an empty lakehouse.

## 3. After each chunk

- [ ] `check_dag_runs.py` shows every date in the chunk as success.
- [ ] Failed date: read the failed task's log first. A DQ gate failure is a data problem, not a hiccup: fix it, then re-run from that date to the end of the chunk with `--reset-dagruns -y` (the command `check_dag_runs.py` prints). Re-running only the failed date leaves later dates wrong: a Saturday and Sunday after a failed Friday used Thursday's FX rates.
- [ ] Row counts match `docs/SANITY_CHECKS.md` for the dates done so far (Bronze totals, Silver counts per domain).
- [ ] `dq_audit_results` has results for every table and date in the chunk, and no `FAIL`.
- [ ] Re-run one finished date. Every table and `dq_audit_results` keep the same counts (idempotency).

## 4. Common problems

| Symptom | Usual cause | Fix |
| :--- | :--- | :--- |
| Run waits 10 minutes, then fails at `sense_landing_files` | No landing files for that date (often: the DAG was unpaused) | Pause the DAG; backfill only dates you have files for |
| Two dates fail together with a Delta write conflict | Two runs or two jobs wrote one table at once | Set `max_active_runs=1` / `max_active_tasks=1`, re-run both dates |
| Backfill "skips" a date that failed before | The run already exists | Add `--reset-dagruns -y` for that date |
| Counts grow after a re-run | A job appends instead of replacing its date | Fix the job to replace its `_batch_date` (or rebuild), then re-run |
| A Spark task hangs with no progress | The worker's cores are taken by another job | One Spark job at a time; check the Spark UI |
