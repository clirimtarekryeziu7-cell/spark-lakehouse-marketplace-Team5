---
name: leakage-audit
description: >-
  Audits gold_employee_churn_features and the inputs of a churn model for target
  leakage with a read-only diagnostic and a review checklist. Use when reviewing
  churn feature engineering, before training or scoring a churn model, or when a
  churn model's score looks too good.
---

# Churn Feature Leakage Audit

Leakage means that a model input holds something nobody could have known on the prediction date. The score looks great in testing and falls apart on new data. This audit is read-only: report findings, do not edit the pipeline, and do not paste feature or model code as a fix.

## 1. Confirm the Definitions

- [ ] Read the churn definitions in the project's `docs/architecture.md`, then compare them with [the churn conventions](./references/churn-conventions.md).
- [ ] Note the cut-off, the as-of date, the population and the label window. If the project documents none, stop and ask; every check below depends on them.

## 2. Audit the Table

This pipes the table into [audit_leakage.py](./scripts/audit_leakage.py). Run it from the project checkout. The `reporting` service mounts the lakehouse read-only, and nothing is written to disk. Replace `<skill-dir>` with this skill's folder.

```bash
docker compose run --rm --no-deps -T -e PYTHONDONTWRITEBYTECODE=1 reporting python -c "import sys; from reporting.db import read_delta_table as r; r('gold/gold_employee_churn_features').to_csv(sys.stdout, index=False)" | python <skill-dir>/scripts/audit_leakage.py
```

- Add `--features "col_a,col_b"` with the exact inputs of your model. Without it, nobody checks what the model really reads.
- Use `--csv <file>` for an existing export and `--json` for structured output.
- Exit code `0` means no `FAIL`, `1` means at least one, and `2` means the input could not be audited. A `WARN` needs an explanation, not always a fix.

| Check | Severity | What a hit means |
| :--- | :--- | :--- |
| `parseable_rows` | FAIL | Wrong number of columns, NULL key, or a bad date or label |
| `unique_snapshot_key` | FAIL | An employee appears twice in one snapshot |
| `cutoff_is_consistent` | FAIL | Several cut-offs in one snapshot, or an as-of date that is not before the cut-off |
| `label_window_is_future` | FAIL | The label window is not the 90 days that start at the cut-off |
| `unobserved_is_not_stayed` | FAIL | "Stayed" (`0`) before the window is over, or no label after it |
| `features_fit_the_window` | FAIL | More days or hours than fit between the first data date and the as-of date, or a negative tenure |
| `peer_median_is_point_in_time` | WARN | `compa_ratio` was normalized with other peers than the employees in the snapshot |
| `forbidden_features` | FAIL | A model input comes from the label, the departure or the version end |
| `features_are_traceable` | WARN | A model input is an employee or snapshot ID, or is not a feature column of this table |
| `no_label_proxy` | WARN | One column alone, or where it is NULL, almost separates leavers from stayers |

`no_label_proxy` reads numeric and true/false columns, and for every column whether it is NULL. It does not judge text values such as `manager_id`.

A clean result here does not prove that nothing leaks. One late timesheet row changes the hours only a little and still fits the window. Section 3 finds that.

## 3. Prove the Features Are Frozen

The best test: later data must not change an old snapshot.

1. Export the table once the wave is complete (for wave 1, after the batch of `2026-01-16`), and keep the file **outside the repository**, because it holds employee data. Delete it when you are done.
2. Load more dates and rebuild the same snapshot.
3. Run the command from section 2 again with `--baseline <first export>`.

| Check | Severity | What a hit means |
| :--- | :--- | :--- |
| `same_cutoff` | FAIL | The cut-off moved. Usually the first export was made before the wave ended: take a new one |
| `population_is_frozen` | FAIL | Employees entered or left the snapshot later |
| `features_are_frozen` | FAIL | A feature changed, so it reads data from after the cut-off |
| `labels_only_get_filled` | WARN | A known label changed. Only NULL to `0` or `1` is expected |

## 4. Review What the Rows Cannot Show

**Features**
- [ ] Every input is limited twice: by its own date (`work_date`, `survey_date`) and by its delivery date (`_batch_date`). A row for an early date that arrived late was not known yet.
- [ ] Employee attributes come from the version valid on the as-of date, never from `is_current`.
- [ ] If an employee has several surveys in a wave, the choice is made among those known at the cut-off.
- [ ] Peer medians use only employees active on the as-of date, with their rates of that day.

**Label**
- [ ] Employees who left on or before the as-of date are not in the population, so they are not counted as future churn.
- [ ] Rows with a NULL label are left out of training and scoring. They are not filled with `0`.
- [ ] Nobody trains before the label window is over: until then the only known labels are leavers.

**Model**
- [ ] Imputation, scaling, encoding and feature selection are fitted on the training part only.
- [ ] The same employee is never in both the training and the test part.
- [ ] For a time-based split, the training label window ends before the test cut-off.
- [ ] The evaluation plan for the holdout is written down. See [the holdout section](./references/churn-conventions.md#holdout).

## 5. Report

1. The cut-off, label window and data range, and the command you used.
2. Each `FAIL`, then each `WARN`, with the column, the example keys and the reason it leaks or does not.
3. Checklist items that failed, with `file:line`, and items you could not verify.
4. Checks that were `SKIP`ped. A skipped check is not a pass.
