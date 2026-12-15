---
name: scd2-audit
description: >-
  Audits SCD Type 2 validity intervals, version-key uniqueness, current-row flags,
  and point-in-time joins on silver_employees_scd2 with a read-only diagnostic and
  a review checklist. Use when verifying employee history tracking, reviewing
  changes to the SCD2 job, or checking labor cost and other joins that depend on it.
---

# SCD Type 2 Audit

Read-only audit of `silver_employees_scd2` and the joins that use it. Report findings; do not edit the pipeline, and do not paste transformation or join code as a fix. Point to the rule that is broken and let the table's owner fix it.

## 1. Confirm the Convention

- [ ] Read the SCD2 section of the project's `docs/architecture.md`, then compare it with [the conventions reference](./references/scd2-conventions.md).
- [ ] Note the interval type, the open-end value and the tracked attributes. If the project documents none, stop and ask; every check below depends on them.

## 2. Run the Structural Audit

This pipes the table into [audit_scd2.py](./scripts/audit_scd2.py). Run it from the project checkout. The `reporting` service mounts the lakehouse read-only, and the rows go straight through the pipe, so no employee data is written to disk. Replace `<skill-dir>` with this skill's folder.

```bash
docker compose run --rm --no-deps -T -e PYTHONDONTWRITEBYTECODE=1 reporting python -c "import sys; from reporting.db import read_delta_table as r; r('silver/silver_employees_scd2').to_csv(sys.stdout, index=False)" | python <skill-dir>/scripts/audit_scd2.py --expect-keys 1200
```

- The defaults are Team5's convention. Use `--interval half-open` or `--open-end null` for a different one.
- Add `--expect-versions` with the count for your window from the reference. Use `--csv <file>` for an existing export and `--json` for structured output.
- Exit code `0` means no `FAIL`, `1` means at least one, and `2` means the input could not be audited. If `2` comes with "the input is empty", the table is usually not built yet.
- A gap is a `FAIL`, because the Team5 history is contiguous by design. Use `--allow-gaps` for a table where gaps are valid, such as one with rehires.

| Check | Severity | What a hit means |
| :--- | :--- | :--- |
| `parseable_rows` | FAIL | Wrong number of columns, NULL key, bad date, or an open end that breaks the convention |
| `unique_version_key` | FAIL | Two versions of one employee start on the same day |
| `no_negative_ranges` | FAIL | A version covers no day |
| `no_overlaps` | FAIL | One work date matches two versions, so labor cost is counted twice |
| `contiguous_history` | FAIL | Work dates inside the gap match no version, so Gold's point-in-time join fails later |
| `single_current` | FAIL | An employee has no current row, or several |
| `current_matches_open_end` | FAIL | `is_current` and `valid_to` disagree |
| `version_count`, `key_count` | FAIL | Counts differ from the expected ones you passed |
| `unchanged_versions_collapsed` | WARN | Snapshots without a tracked change opened a version |

## 3. Review What the Rows Cannot Show

**History build**
- [ ] A change in any one tracked attribute is enough to open a new version, including a change to or from `NULL`. Several attributes changing in the same snapshot open one version, not one each.
- [ ] Re-running any `batch_date`, in any order, gives the same history.
- [ ] Bronze rows = valid snapshots + quarantined rows, and every excluded row has `dq_reasons`.
- [ ] ERROR checks run before the table is overwritten, and their results for this `run_id` are in `dq_audit_results`.

**Point-in-time joins** (timesheets, surveys, `gold_project_profitability`, churn features)
- [ ] The join uses the fact's own date, with boundaries that match the interval convention.
- [ ] `is_current` is not used as a stand-in for "valid on that date".
- [ ] The fact row count is the same before and after the join; unmatched facts are counted, not dropped silently.
- [ ] A fact on the last day of a version, and one on the first day of the next, each match exactly one version.

**Edge cases**
- [ ] Each edge case in [the conventions reference](./references/scd2-conventions.md) still has a passing test.

## 4. Report

1. The convention, the date window and the command you used.
2. Each `FAIL`, then each `WARN`, with the example keys and the downstream effect.
3. Checklist items that failed, with `file:line`, and items you could not verify.
4. Checks that were `SKIP`ped. A skipped check is not a pass.
