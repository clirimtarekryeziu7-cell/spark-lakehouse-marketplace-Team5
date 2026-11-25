---
name: airflow-backfill-planner
description: >-
  TODO scaffold for planning idempotent Airflow DAG runs and multi-day backfills
  across the 14-day slice, 200-day dataset, and 70-day holdout. Use when wiring
  dags/medallion_daily_dag.py or verifying weekend fx_rates handling.
---

# Airflow Backfill Planner (`TODO` Student Scaffold)

> **Student Exercise (`TODO`):** Adapt this planning checklist to document your exact Airflow backfill commands, dependency checks, and recovery runbook (`docs/runbook.md`). Do **not** place solution DAG code in this skill.

## Date Windows to Plan Around

- **14-day rapid iteration slice:** `2026-01-01` to `2026-01-14`
- **200-day student development dataset:** `2026-01-01` to `2026-07-19`
- **70-day evaluation holdout:** `2026-07-20` to `2026-09-27`

## Backfill & Idempotency Checklist

1. **Task Graph & Parameterization**
   - [ ] Confirm every task in `dags/medallion_daily_dag.py` receives `{{ ds }}` (and `{{ run_id }}` for DQ audit traceability) rather than wall-clock `today()`.
   - [ ] Confirm `sense_landing_files` accounts for **weekday-only `fx_rates`** (no raw partition on Saturdays/Sundays) and pulse-wave cadence for `employee_surveys`.

2. **Re-Run & Out-of-Time Readiness**
   - [ ] Test running the same `batch_date` twice and confirm Bronze, Silver, Gold, and `dq_audit_results` contain zero duplicate records.
   - [ ] Confirm jobs handle previously unseen dates cleanly so a fresh daily drop (simulating `2026-07-20`+) processes without hardcoded date lists.

3. **Student Extensions (`TODO`)**
   - [ ] Add your verified `airflow dags backfill` CLI flags (`--start-date`, `--end-date`, `--reset-dagruns` policies) and expected runtime notes.
   - [ ] Link failure recovery steps to `docs/runbook.md`.
