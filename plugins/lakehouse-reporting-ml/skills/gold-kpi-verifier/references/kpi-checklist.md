# Gold KPI Checklist

Definitions follow `docs/SANITY_CHECKS.md` §2. Amounts and percentages count as equal when they agree to 0.01.

## 1. Grains

| Mart | One row per | Notes |
| :--- | :--- | :--- |
| `gold_project_profitability` | `(project_id, year_month)` | |
| `gold_project_profitability_summary` | `project_id` | the same totals over all months; written after the monthly mart |
| `gold_department_finance` | `(department, category, year_month)` | department-level HR metrics repeat on each category row: never sum them across categories |
| `gold_client_engagement` | `(client_id, client_tier, event_type, event_date)` | |
| `gold_hr_enps_analytics` | `(department, seniority_level, work_mode, survey_wave)` | |
| `gold_hr_attrition` | `(department, work_mode, compa_ratio_bucket, survey_wave)` | headcount on the wave's first day; leavers within 90 days |
| `gold_survey_comments` | `comment_id` | one written comment; `comment_id` changes on every rebuild |
| `gold_employee_churn_features` | `(emp_id, snapshot_wave)` | one snapshot per survey wave; `emp_id` alone if you build one snapshot |

## 2. Formulas and what a failure usually means

| Check | Rule | A FAIL usually means |
| :--- | :--- | :--- |
| `not_empty` (every mart) | the mart has rows | an empty Silver input or a join that matched nothing; every other check would pass on 0 rows |
| `net_revenue_formula` | `net_revenue_eur = invoiced_revenue_eur + credit_notes_eur` | credit notes were made positive, or summed into invoiced revenue |
| `credit_notes_not_positive` | `credit_notes_eur ≤ 0` | the sign of credit notes was flipped (`ABS`) |
| `gross_margin_formula` | `gross_margin_eur = net_revenue_eur − labor_cost_eur` | margin computed from invoiced instead of net revenue |
| `gross_margin_pct_zero_guard` | NULL when `net_revenue_eur = 0` | division by zero not guarded |
| `gross_margin_pct_filled` | filled wherever `net_revenue_eur` ≥ 0.01 | the zero-revenue guard also blanks normal months |
| `gross_margin_pct_formula` | `gross_margin_eur / net_revenue_eur × 100` | ratio not multiplied by 100, or computed before aggregation |
| `budget_utilization_formula` | `labor_cost_eur / budget_eur × 100` where `budget_eur > 0` | budget read as a string, or per month vs per project mixed up |
| `net_revenue_matches_silver` | per project, `SUM(net_revenue_eur) = SUM(silver_invoices.amount_eur)` | invoices lost in a join (e.g. inner join to a table without that month) or counted twice |
| `billable_hours_match_silver` | per project, `SUM(billable_hours)` = `SUM(silver_timesheets.hours)` | timesheets dropped or repeated by a join (for example overlapping SCD2 versions) |
| `summary_matches_monthly` | per project, summary net revenue, hours and labour = sums of its monthly rows | the summary is from an older run than the monthly mart (its write failed), or a join in one of them drops rows |
| `summary_budget_utilization_formula` | as `budget_utilization_formula`, over all months | per-month and per-project budget mixed up |
| `expenses_match_silver` | `SUM(expense_count)` = Silver rows; EUR totals equal | expenses dropped or duplicated by a join |
| `utilization_formula` | `billable_hours / available_hours × 100` | capacity cut at the run's batch date instead of the last day of data |
| `utilization_above_100` (WARN) | ≤ 100% | weekend hours are billable but add no capacity; investigate only if far above 100% |
| `events_match_silver` | `SUM(event_count)` = `silver_crm_events` rows | events dropped by a join to clients, or one event in two rows |
| `counts_within_events` | `event_count` > 0; latency samples, rate-limited and critical tickets ≤ `event_count` | a count taken over the wrong group or event type |
| `latency_only_for_api_calls` | avg and p95 latency NULL except for `api_call` | latency filled with 0 for other events, which drags averages down |
| `enps_in_range` | −100 ≤ eNPS ≤ +100 | scores not on the 0–10 scale, or a ratio not × 100 |
| `respondents_add_up` | promoters + passives + detractors = respondents | out-of-range scores counted, or passives dropped |
| `enps_filled` | filled wherever `respondent_count` > 0 | the score was not computed, or hidden in the mart instead of the dashboard |
| `enps_formula` | `(promoters − detractors) / respondents × 100` | passives left out of the denominator |
| `terminations_within_headcount` | headcount > 0, leavers ≤ headcount | leavers counted from outside the wave's population |
| `attrition_rate_formula` | each rate = its terminations / headcount, as a share 0–1 | rate stored as a percentage, or total ≠ voluntary + involuntary |
| `comment_text_filled` | every row has text | blank comments not filtered out |
| `only_documented_columns` | only the 12 documented columns (an allow-list) | a new column (`emp_id`, `survey_date`, `manager_id`, …) that can tie the free text to a person |
| `visible_groups_of_5` | every group of rows with the same visible wave, department, seniority, work mode and category has ≥ 5 rows | a small group left visible; fewer than 5 rows always means fewer than 5 people |
| `suppressed_rows_hide_attributes` | suppressed rows show no seniority or work mode | the small-group rule flags rows without blanking them |
| `hidden_category_hides_score` | NULL `enps_category` ⇒ NULL Q01/OVERALL score | the score gives the hidden category away |
| `compa_ratio_formula` | `hourly_rate_eur` ÷ the mart's own `peer_median_rate_eur` | the ratio was computed from a different rate or peer group than the stored one (mean vs median is a manual check, §3) |
| `reads_gold_only` | `reporting/` never reads Landing, Bronze or Silver | logic placed in the dashboard instead of a Gold mart |

## 3. Manual checks (not automated)

- [ ] **Point-in-time labour cost:** pick one employee whose `hourly_rate_eur` changed inside the data window. Check by hand that hours before the change are costed at the old rate and hours after at the new one (SANITY_CHECKS §2.2), never at `is_current`. Make sure your Gold job has its own check that every timesheet matches exactly one SCD2 version.
- [ ] Each of the 4 dashboard views renders without errors on the 14-day slice and on the 200-day run.
- [ ] Every chart has a text or table version, and status is never shown by colour alone.
- [ ] **compa_ratio peer median:** for one department and seniority level, compute the median `hourly_rate_eur` of the active employees by hand and compare it with `peer_median_rate_eur` (a mean gives a different number).
- [ ] Small groups (fewer than 5 respondents) are hidden in eNPS and attrition views.
- [ ] Each dashboard label matches the KPI it shows (net vs invoiced revenue, headcount definition, eNPS range).
- [ ] Re-running an old batch date leaves every Gold mart unchanged (run the verifier before and after; the counts must match).
