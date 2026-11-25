---
name: leakage-audit
description: >-
  TODO scaffold for auditing gold_employee_churn_features and churn model
  training inputs against target leakage before evaluating on the 70-day holdout.
  Use when reviewing ML feature engineering or churn evaluation scripts.
---

# ML Feature Leakage Audit (`TODO` Student Scaffold)

> **Student Exercise (`TODO`):** Expand this leakage-prevention checklist before training or scoring churn models on `gold_employee_churn_features`.

## Point-in-Time Leakage Checklist

1. **Strict Temporal Boundary (Wave 1 / Day 17 Cut)**
   - [ ] Confirm all predictor features (`compa_ratio`, `tenure_years`, `months_since_promotion`, `work_mode`, `distance_km`, `manager_id`, early `timesheets` averages/weekend counts, Wave 1 `enps_score` and `Q02–Q10`) are computed strictly on or before the Wave 1 / Day 17 cutoff.
   - [ ] Confirm employees who terminated *before* or *on* the feature cutoff are handled consistently (not counted as future churn targets).

2. **Forbidden Post-Cutoff Columns**
   - [ ] Verify `termination_date`, `churn_type`, `is_active` snapshots after the cutoff, and any post-cutoff survey/timesheet signals are **excluded** from model input features.
   - [ ] Verify `churned_within_quarter` (`0/1`) represents strictly future churn in the prediction horizon and never leaks into normalization or median `compa_ratio` computations computed on future data.

3. **Out-of-Time Holdout Readiness (`2026-07-20` – `2026-09-27`)**
   - [ ] *(TODO)* Document your train/validation split strategy on the 200-day dev window and how feature parity is verified on unseen holdout records.
