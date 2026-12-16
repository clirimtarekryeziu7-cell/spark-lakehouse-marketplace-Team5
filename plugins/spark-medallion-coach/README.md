# `spark-medallion-coach`

Read-only checks for the Bronze and Silver layers of `spark-lakehouse-starter`, plus Spark skew evidence and an SCD Type 2 audit.

## Included Skills

- **`skills/bronze-silver-checklist/`**: Verifies the Bronze and Silver Delta tables with `scripts/check_bronze_silver.py`: metadata columns, raw row counts, unique keys, Silver rules, quarantine reasons, no silently lost rows, and the reference counts in `docs/SANITY_CHECKS.md`. Runs its queries in the read-only `reporting` container.
- **`skills/spark-skew-inspector/`**: Collects skew evidence for the `crm_events` join (`VIP_CORP_001`) from the Spark History Server (`:18080`) with `scripts/summarize_skew.py`: stage durations, task quantiles, records and shuffle bytes per task, and a before/after table for `docs/architecture.md`.
- **`skills/scd2-audit/`**: Audits `silver_employees_scd2` with `scripts/audit_scd2.py`: validity intervals, version keys, current-row flags and point-in-time joins, plus a review checklist.

## Quick Usage

Once installed, ask:
- *"Check my Bronze and Silver tables against SANITY_CHECKS."*
- *"Compare the skew of the crm_events join before and after my optimization."*
- *"Audit the SCD2 history of silver_employees_scd2."*

> Every skill only reads: it reports findings and never edits the pipeline or writes to the lakehouse.
