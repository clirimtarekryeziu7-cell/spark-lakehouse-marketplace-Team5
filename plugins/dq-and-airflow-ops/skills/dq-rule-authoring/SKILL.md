---
name: dq-rule-authoring
description: >-
  Guides adding or changing a Data Quality rule: choosing ERROR or WARN, naming
  it, wiring it into a gate, testing it and documenting it, plus a read-only
  audit of dq_audit_results against the documented rule catalog. Use when adding
  or reviewing DQ checks, wiring dq_*_gate tasks, or when a check is missing from
  the DQ dashboard.
---

# DQ Rule Authoring

A workflow for one new or changed DQ rule. Rule code belongs in the project (`dq/checks.py` or the job), never in this skill. Guide and review; do not paste a finished rule.

## 1. Decide

- [ ] **What breaks if this is wrong?** If you cannot name the wrong number or failed job downstream, you may not need the rule.
- [ ] **Is it covered already?** Look in the DQ section of `docs/architecture.md` and in `dq/checks.py`. Prefer a shared check with new arguments over a new function.
- [ ] **Severity:**

| Severity | Use it when | Effect |
| :--- | :--- | :--- |
| `ERROR` | Publishing the table would be wrong: missing or duplicate keys, lost rows, NULL EUR amounts | Task fails, table is not written |
| `WARN` | The rows are handled (quarantined or kept on purpose), but someone should know | Logged, pipeline continues |
| `INFO` | It is only a metric, such as `row_count` | Always `PASS` |

- [ ] **What is counted?** Write down what `failed_count` and `total_count` mean, and the threshold with its reason. A known daily level of bad rows needs a threshold above it, or the warning is always on and gets ignored.
- [ ] Check the required rules in `docs/STUDENT_ASSIGNMENT.md` section 4.3 before inventing new ones.

## 2. Name It

- [ ] If another table already has this check, use the same `check_name`. Otherwise, pick any clear lower snake_case name. [Names already in use](./references/naming-and-traps.md) are listed for lookup.
- [ ] Use the output table's name as `table_name`, for quarantine checks too.

## 3. Wire It

- [ ] Results go through the shared audit writer first and the gate second, so a failure is still recorded.
- [ ] `ERROR` rules run before the table they protect is written.
- [ ] `run_id` and `batch_date` come from the orchestrator and are passed through, never today's date.
- [ ] Read [the traps](./references/naming-and-traps.md#2-traps). Each one makes a rule look fine while it checks nothing.

## 4. Test It

Use small synthetic DataFrames. Cover the cases that apply:

| Case | Expect |
| :--- | :--- |
| Clean rows | `PASS`, `failed_count` 0 |
| One bad row | `FAIL` for ERROR, `WARN` for WARN, with the exact `failed_count` |
| Exactly at the threshold, and one row over | `PASS`, then `WARN` |
| NULL in the checked column | Counted on purpose, one way or the other |
| 0 rows | The result you decided on, not whatever happens |
| A failing ERROR rule in the job | The gate raises, the result is recorded, the published table is unchanged |
| Same `batch_date` run twice | Same number of audit rows |

## 5. Document It

- [ ] Add a row to the rule table in `docs/architecture.md`: layer, table, check name, severity, rule and threshold, action. Edit only your own tables' rows.
- [ ] Record the result on real data in `docs/qa_verification.md`.

## 6. Audit the Results

Rebuild the table first. Old audit rows keep the severity and rules of the code that wrote them, so a mismatch may only mean the results are out of date.

This pipes the results into [audit_dq_results.py](./scripts/audit_dq_results.py). Run it from the project checkout. The `reporting` service mounts the lakehouse read-only. Replace `<skill-dir>` with this skill's folder, and `<table>.<check>` with your new rule.

```bash
docker compose run --rm --no-deps -T -e PYTHONDONTWRITEBYTECODE=1 reporting python -c "import sys; from reporting.db import read_delta_table as r; r('dq/dq_audit_results').to_csv(sys.stdout, index=False)" | python <skill-dir>/scripts/audit_dq_results.py --catalog docs/architecture.md --require <table>.<check>
```

Exit code `0` means none of the checks below has a `FAIL` (failed DQ rows in the table do not count), `1` means at least one does, and `2` means the input could not be audited; "the input is empty" usually means no results have been written yet. Use `--json` for structured output.

Rows whose Table cell says "all …" are checked loosely: they cover every table of their layer except the ones named after "except", and `documented_rules_recorded` skips them. A row that says "same checks as `<table>`" (the churn job's later waves) uses that table's rules.

| Check | Severity | What a hit means |
| :--- | :--- | :--- |
| `required_rules_recorded` | FAIL | Your rule has no result: not wired, misnamed, or overwritten |
| `known_severity` | FAIL | A misspelled severity, so a failure never blocks |
| `status_matches_severity` | FAIL | For example, a `WARN` rule recorded as `FAIL` |
| `counts_explain_status` | FAIL | A failure with 0 failed rows, or invalid counts |
| `check_names_snake_case` | FAIL | The name breaks the convention |
| `one_row_per_check` | FAIL | Two rules on one table share a name |
| `one_run_per_table_and_date` | FAIL | Results were written without the shared writer |
| `severity_matches_catalog` | FAIL | Code and documentation disagree, or the results are old |
| `recorded_rules_documented` | WARN | The rule table is missing a row |
| `documented_rules_recorded` | WARN | Documented, but no result for a table that does have others |
| `stable_severity` | WARN | Severity changed between dates; rebuild the older ones |
| `hard_rules_saw_rows` | WARN | An `ERROR` rule has only ever run on 0 rows |

The audit checks that rules are recorded correctly. It cannot tell whether a rule tests the right thing; that is what the tests and a reviewer are for.
