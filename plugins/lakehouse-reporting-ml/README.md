# `lakehouse-reporting-ml`

Checks for the Gold marts, the Streamlit/DuckDB reporting layer and the churn model's features in `spark-lakehouse-starter`.

## Included Skills

- **`skills/gold-kpi-verifier/`**: Verifies all 8 Gold marts against `docs/SANITY_CHECKS.md` and `docs/architecture.md` with `scripts/check_gold_kpis.py`: grain uniqueness, metric formulas, signs and ranges, reconciliation with Silver, the privacy rules of the survey comments, and that `reporting/` reads only Gold tables.
- **`skills/leakage-audit/`**: Audits `gold_employee_churn_features`, its later test snapshots and the inputs of a churn model for target leakage with `scripts/audit_leakage.py`: cut-off and label window, features that could not be known yet, label proxies, frozen snapshots (`--baseline`) and whether the test is really out-of-time (`--test`).

## Quick Usage

Once installed, ask:
- *"Verify the Gold marts after my change to gold_project_profitability."*
- *"Audit my churn features and model inputs for leakage."*
- *"Is my churn test snapshot a fair out-of-time test?"*
