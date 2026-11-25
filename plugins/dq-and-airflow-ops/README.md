# `dq-and-airflow-ops` (`TODO` Student Scaffold)

Starter engineering workflows for Airflow orchestration, incremental backfills, and PySpark Data Quality rules in `spark-lakehouse-starter`.

## Included `TODO` Skill Scaffolds

- **`skills/airflow-backfill-planner/`**: Runbook scaffold for safe incremental and backfill execution across the 14-day dev slice, 200-day dev window, and 70-day grading holdout (including weekend `fx_rates` awareness).
- **`skills/dq-rule-authoring/`**: Workflow scaffold for adding new `ERROR`/`WARN` rules in `dq/checks.py` using `dq/framework.py`, wiring Airflow gates, and writing unit tests.
