---
name: scd2-audit
description: >-
  TODO scaffold for auditing SCD Type 2 validity intervals, key uniqueness, and
  point-in-time joins on silver_employees_scd2. Use when verifying employee
  history tracking or labor cost joins.
---

# SCD Type 2 Audit (`TODO` Student Scaffold)

> **Student Exercise (`TODO`):** Extend this skill with your team's chosen SCD Type 2 interval convention and automated audit queries (without storing transformation code here).

## Audit Checklist

1. **Document Interval Semantics**
   - [ ] Record whether your `silver_employees_scd2` table uses **closed** (`[valid_from, valid_to]`) or **half-open** (`[valid_from, valid_to)`) intervals and what sentinel or `NULL` value denotes current rows (`is_current = true`).

2. **Structural Integrity Checks**
   - [ ] Verify `(emp_id, valid_from)` is unique across `silver_employees_scd2`.
   - [ ] Verify there are zero overlapping validity intervals per `emp_id` and no negative ranges (`valid_to < valid_from`).
   - [ ] Verify exactly one `is_current = true` row exists per active/latest employee record.

3. **Tracked Attribute & Point-in-Time Join Audit**
   - [ ] Confirm changes in `department`, `role`, `hourly_rate_eur`, `is_active`, `termination_date`, and `churn_type` create new versions rather than overwriting history.
   - [ ] Confirm downstream `gold_project_profitability` joins `silver_timesheets` to `silver_employees_scd2` using the boundary condition matching your interval convention (`work_date` vs. `valid_from` / `valid_to`).
   - [ ] *(TODO)* Document edge cases observed in `employees` snapshots (e.g., same-day changes or terminations) and reference your `pytest` tests.
