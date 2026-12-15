---
name: leakage-audit
description: >-
  Audits gold_employee_churn_features, its later test snapshots and the inputs of
  a churn model for target leakage with a read-only diagnostic and a review
  checklist. Use when reviewing churn feature engineering, before training or
  scoring a churn model, when checking that a test is really out-of-time, or when
  a churn model's score looks too good.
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

- Add `--features "col_a,col_b"` with the exact inputs of your model. Without it, nobody checks what the model really reads. Copy the list from the training script, not from memory.
- A ratio the model computes itself, such as `weekend_share` = `weekend_days_worked` ÷ `days_worked`, gets a `WARN` from `features_are_traceable`. That is expected: name its columns in the report and check that both are features.
- For a table with one snapshot per cut-off date, such as `gold_employee_churn_features_eval`, add `--snapshot-column cutoff_date` and export one cut-off at a time (section 4). Every snapshot there comes from the same survey wave, so `snapshot_wave` cannot tell them apart.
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

## 4. Check the Out-of-Time Test

A churn model is tested on a later snapshot: training labels must be complete before the test's cut-off, or the model has seen departures after the test's prediction date. Export both snapshots to files **outside the repository**, then compare them. `query_delta` passes the cut-off as a parameter, and `LAKEHOUSE_ROOT` points at the lakehouse that holds the data you trained on.

```bash
docker compose run --rm --no-deps -T -e PYTHONDONTWRITEBYTECODE=1 reporting python -c "import sys; from reporting.db import query_delta as q; q('SELECT * FROM {t} WHERE snapshot_wave = 1', t='gold/gold_employee_churn_features').to_csv(sys.stdout, index=False)" > <outside-repo>/train.csv
docker compose run --rm --no-deps -T -e PYTHONDONTWRITEBYTECODE=1 reporting python -c "import sys; from reporting.db import query_delta as q; q('SELECT * FROM {t} WHERE cutoff_date = CAST(? AS DATE)', [sys.argv[1]], t='gold/gold_employee_churn_features_eval').to_csv(sys.stdout, index=False)" <test-cutoff> > <outside-repo>/test.csv
python <skill-dir>/scripts/audit_leakage.py --csv <outside-repo>/train.csv --test <outside-repo>/test.csv --features "<model inputs>"
python <skill-dir>/scripts/audit_leakage.py --csv <outside-repo>/test.csv --snapshot-column cutoff_date --horizon-days <its label days> --features "<model inputs>"
```

The first audit compares the two snapshots, the second checks the test rows on their own. In Windows PowerShell 5, `>` writes UTF-16; the script reads that too. Delete both files when you are done.

| Check | Severity | What a hit means |
| :--- | :--- | :--- |
| `test_after_training_labels` | FAIL | A test cut-off is on or before the last day of a training label window. Wave 1 labels end on 2026-04-16, so wave 2 (cut-off 2026-02-28) is not a valid test |
| `same_label_window` | WARN | Training and test labels cover a different number of days, such as 90 and the holdout's 70. ROC-AUC stays comparable; the share of leavers and the average precision do not |
| `test_has_model_inputs` | FAIL | A model input is a column of the training export but not of the test export |
| `features_comparable_over_time` | WARN | A model input is a count that grows with the days before the as-of date (`days_worked`, `total_hours`, `weekend_days_worked`), so the same habits give other values at a later cut-off |

The same employees may be in both snapshots: that is expected in an out-of-time test, because their test labels are about a later period.

## 5. Review What the Rows Cannot Show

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
- [ ] Imputation, scaling and encoding sit inside one pipeline that is fitted on the training rows only, so medians and categories never come from the test.
- [ ] For a random split within one snapshot, the same employee is never in both parts. For a test on a later snapshot, section 4 applies instead.
- [ ] Nothing is chosen on the test: no tuning, threshold or feature selection, and no picking the best of several models afterwards. If there are too few leavers for a separate validation period, report every model's result.
- [ ] The score has a confidence interval. With about 40 training and 70 test leavers, a difference of a few points of ROC-AUC between models may be chance.
- [ ] Feature importance is measured on the test rows, for example by shuffling one feature at a time. One feature that carries most of the score is a lead to check for leakage, like an ROC-AUC above about 0.95.
- [ ] An unsupervised comparison, such as an anomaly score, is fitted without labels and only scored against them.
- [ ] Only totals are written. Scores per employee come from survey answers, so they are not stored or shown.
- [ ] The evaluation plan for the holdout is written down. See [the holdout section](./references/churn-conventions.md#holdout).

## 6. Report

1. The cut-off, label window and data range of each snapshot, the model inputs, and the commands you used.
2. Each `FAIL`, then each `WARN`, with the column, the example keys and the reason it leaks or does not.
3. Checklist items that failed, with `file:line`, and items you could not verify.
4. Checks that were `SKIP`ped. A skipped check is not a pass.
