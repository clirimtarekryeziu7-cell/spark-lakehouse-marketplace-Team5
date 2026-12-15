# `dq-and-airflow-ops`

Backfill planning for the medallion Airflow DAG and Data Quality rule authoring for `spark-lakehouse-starter`.

## Included Skills

- **`skills/airflow-backfill-planner/`**: Plans the 14-day, 200-day and holdout backfills with `scripts/plan_backfill.py` (weekday `fx_rates`, survey-wave dates, run-time estimate, chunked `airflow dags backfill` commands), and checks a running or stopped backfill with `scripts/check_dag_runs.py`, which lists succeeded, failed and missing dates with the exact re-run commands.
- **`skills/dq-rule-authoring/`**: Guides adding or changing a DQ rule (ERROR or WARN, naming, gate wiring, tests, documentation), with `scripts/audit_dq_results.py` as a read-only audit of `dq_audit_results` against the documented rule catalog.

## Quick Usage

Once installed, ask:
- *"Plan the 200-day backfill and estimate how long it takes."*
- *"My backfill stopped. Which dates do I need to re-run?"*
- *"I want to add a WARN rule for late timesheets. Walk me through it."*
