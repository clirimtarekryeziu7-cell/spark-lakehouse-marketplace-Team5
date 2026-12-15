---
name: gold-kpi-verifier
description: >-
  Verifies the Gold marts and the Streamlit/DuckDB reporting layer of a
  spark-lakehouse-starter checkout against the KPI definitions in
  docs/SANITY_CHECKS.md: grain uniqueness, metric formulas, signs and ranges
  and reconciliation with Silver, plus a check that
  reporting/ reads only Gold tables. Use after building or changing a Gold mart,
  before a backfill or holdout run, before opening or approving a Gold or
  reporting PR, or when a dashboard number looks wrong.
---

# Gold KPI & Reporting Verifier

Read-only checks that a Gold mart says what `docs/SANITY_CHECKS.md` §2 says it should. Each check returns how many rows break a rule; any `FAIL` means a number on the dashboard can be wrong.

## Workflow

1. **Build what you want to check** (Silver, then the Gold marts) for at least one batch date. Marts that are not built yet show as `SKIP`, so the verifier is useful from the first mart on.

2. **Run the verifier** from the `spark-lakehouse-starter` root, with the stack up (`docker compose up -d`):

   ```bash
   python /path/to/plugins/lakehouse-reporting-ml/skills/gold-kpi-verifier/scripts/check_gold_kpis.py --project-root .
   ```

   The script itself needs only the Python standard library. Its DuckDB queries run inside the `reporting` container, which mounts `lakehouse/` read-only.

   Useful flags:
   - `--local` — run DuckDB on this machine instead (needs `pip install duckdb`; add `--lakehouse <path>` if the lakehouse is elsewhere).
   - `--service` / `--container-lakehouse` — if your compose service or mount path differs from the starter's (`reporting`, `/opt/workspace/lakehouse`).
   - `--json` — structured results for CI or a PR comment.

   Exit status is `1` when any check fails, `0` otherwise (`WARN` and `SKIP` do not fail).

3. **Read each `FAIL`** with [the KPI checklist](./references/kpi-checklist.md): it gives each mart's grain, the formula behind every check, and where a failure usually comes from. The script prints a hint for the common ones.

4. **Check what the script cannot:** the manual items in the checklist (§3): each of the 4 dashboard views renders on the 14-day slice and on 200 days, small groups are hidden, and labels match the KPI definitions.

5. **Record the evidence.** Paste the summary line (`N PASS, N FAIL, N WARN, N SKIP`) and any WARN into `docs/qa_verification.md` with the batch date and commit.

## What it checks

| Mart | Checks |
| :--- | :--- |
| every mart | not empty; grain unique and not NULL |
| `gold_project_profitability` | net revenue = invoiced + credit notes; credit notes ≤ 0; gross margin; `gross_margin_pct` NULL when net revenue is 0, filled from 0.01 up, and correct; budget utilization; labour cost ≥ 0; net revenue and billable hours reconcile with Silver per project (point-in-time labour cost: manual check, see the checklist) |
| `gold_project_profitability_summary` | net revenue, hours and labour cost = the sums of each project's monthly rows; budget utilization |
| `gold_department_finance` | expense count and EUR reconcile with `silver_expenses`; utilization formula (WARN above 100%) |
| `gold_client_engagement` | `SUM(event_count)` = `silver_crm_events` rows; counts within `event_count`; latency only on `api_call` |
| `gold_hr_enps_analytics` | eNPS in −100..+100 and filled where there are respondents; respondents add up; eNPS formula with passives in the denominator |
| `gold_hr_attrition` | terminations within headcount; voluntary, involuntary and total rate = terminations / headcount (0–1) |
| `gold_survey_comments` | comment text filled; only the 12 documented columns (so no `emp_id`, `survey_id`, `survey_date` or any new column); every visible group has at least 5 rows; suppressed rows hide seniority and work mode; a hidden eNPS category hides the Q01/OVERALL score |
| `gold_employee_churn_features` | `compa_ratio` matches the stored peer median (median vs mean: manual) |
| `reporting/` | no reads from Landing, Bronze or Silver |

A check whose columns a team named differently is `SKIP`ped with the missing column named. Rename it in `CHECKS` in the script, or add the column.

## Scope

This skill verifies results; it does not build marts. Leakage in churn features has its own skill (`leakage-audit`).

## References & Scripts

- Verifier: [check_gold_kpis.py](./scripts/check_gold_kpis.py)
- Grains, formulas, failure causes and manual checks: [kpi-checklist.md](./references/kpi-checklist.md)
