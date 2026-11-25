---
name: dq-rule-authoring
description: >-
  TODO scaffold for authoring new HARD (ERROR) and SOFT (WARN) Data Quality checks
  in dq/checks.py, logging to dq_audit_results via dq/framework.py, and testing
  them. Use when adding DQ rules or wiring dq_*_gate Airflow tasks.
---

# DQ Rule Authoring (`TODO` Student Scaffold)

> **Student Exercise (`TODO`):** Use this checklist as a template workflow when implementing new rules in `dq/checks.py`. Keep rule implementations in `spark-lakehouse-starter`, not inside this skill.

## Rule Authoring Workflow

1. **Review the Shared Contract (`dq/framework.py`)**
   - [ ] Inspect `DQCheckResult`, `DQ_AUDIT_SCHEMA`, and `DQGateFailedError` in `dq/framework.py`.
   - [ ] Decide whether the new rule is **Hard (`severity="ERROR"`)** (blocks pipeline via `DQGateFailedError`) or **Soft (`severity="WARN"`)** (logs warning metric and allows quarantine flow to continue).

2. **Align with Assignment Requirements (`docs/STUDENT_ASSIGNMENT.md` Section 4.3)**
   - [ ] Hard rules covered: schema/non-null PKs, non-empty mandatory daily partitions (weekday-aware for `fx_rates`), SCD2 `(emp_id, valid_from)` uniqueness + zero overlaps, zero `NULL` EUR amounts after FX conversion.
   - [ ] Soft rules covered: quarantine ratio threshold (e.g., `> 8%`), orphan invoice rate, duplicate rate, zombie timesheet count, missing written survey comments.

3. **Wire Gates & Unit Tests**
   - [ ] Call the new check from the appropriate `dq_bronze_gate`, `dq_silver_gate`, or `dq_gold_gate` step and persist results into `dq_audit_results`.
   - [ ] Write a synthetic PySpark DataFrame unit test in `tests/` covering both `PASS` and `FAIL`/`WARN` inputs.
   - [ ] *(TODO)* Document your team's naming convention for `check_name` values here.
