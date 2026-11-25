---
name: gold-kpi-verifier
description: >-
  TODO scaffold for cross-checking Gold data marts and Streamlit/DuckDB reporting
  views against docs/SANITY_CHECKS.md KPI definitions. Use when verifying Gold
  marts or reporting/app.py tabs.
---

# Gold KPI & Reporting Verifier (`TODO` Student Scaffold)

> **Student Exercise (`TODO`):** Customize this checklist to validate your 5 Gold marts and 4 Streamlit dashboard views (`reporting/app.py`, `reporting/db.py`) without placing copy-paste SQL or Spark solutions here.

## 1. Gold Layer Coverage Checklist

- [ ] `gold_project_profitability` — grain `(project_id, year_month)` + summary view; labor cost uses point-in-time `silver_employees_scd2` rates on `work_date`.
- [ ] `gold_department_finance` — grain `(department, category, year_month)`.
- [ ] `gold_client_engagement` — grain `(client_id, client_tier, event_type, event_date)`.
- [ ] `gold_hr_enps_analytics` — grain `(department, seniority_level, work_mode, survey_wave)`.
- [ ] `gold_employee_churn_features` — grain `emp_id` (point-in-time cut at Wave 1 / Day 17).

## 2. KPI Consistency & Reporting Layer Checks

- [ ] Cross-check all metric definitions (eNPS range `-100..+100`, net revenue including negative credit notes, zero-division `NULL` guard on `gross_margin_pct`, `compa_ratio`) against `docs/SANITY_CHECKS.md` Section 2.
- [ ] Verify `reporting/app.py` reads strictly from **Gold** tables and **`dq_audit_results`** via `reporting/db.py` (never directly from Landing or Bronze).
- [ ] Verify all 4 required views render without errors on both the 14-day slice and 200-day dataset.
- [ ] *(TODO)* Add automated DuckDB row-count / schema smoke checks in `./scripts/` if desired.
