# Churn Conventions

Team5's definitions for `gold_employee_churn_features`. The project's `docs/architecture.md` wins if the two differ.

## Dates

| Term | Meaning | Wave 1 | Wave 2 |
| :--- | :--- | :--- | :--- |
| Survey wave | First to last survey date | Jan 9–16 | Feb 20–27 |
| Cut-off | Day after the wave ends. Features use only earlier data | 2026-01-17 (day 17) | 2026-02-28 |
| As-of date | Cut-off − 1. Attributes are the ones valid on this day | 2026-01-16 | 2026-02-27 |
| Label window | 90 days: cut-off to cut-off + 89 | to 2026-04-16 | to 2026-05-28 |

The wave's end is read from the data. With only 14 days loaded, the last survey so far is Jan 14, so the cut-off is still Jan 15. Such a snapshot is fine for testing the job, but not for training, and not as a baseline.

## Columns

| Group | Columns | Model input? |
| :--- | :--- | :--- |
| Key | `emp_id`, `snapshot_wave` | No. They identify a row |
| Anchor | `cutoff_date`, `as_of_date` | No. The same for the whole snapshot |
| Features | Attributes, `compa_ratio`, tenure, promotion, early timesheets, the wave's eNPS and Q02–Q10 | Yes |
| Label | `churned_within_quarter` | No. This is the answer |
| Label details | `churn_type`, `label_horizon_end`, `label_observed` | No. They describe the answer |
| Not in the table | `termination_date`, `is_active`, `is_current`, `valid_to` | No. They reveal the departure or a later change |

`manager_id` is a valid feature, but with few people per manager a model can memorize it. Compare the score with and without it.

## Label States

| `churned_within_quarter` | `label_observed` | Meaning |
| :--- | :--- | :--- |
| `1` | either | Left in the window. Known as soon as the departure is in the data |
| `0` | `true` | Stayed for the whole window |
| NULL | `false` | Not known yet. Never read this as "stayed" |

## Is It Leakage?

| What you see | Usually | Check |
| :--- | :--- | :--- |
| One column almost separates leavers from stayers | Leakage | When was the value known? Run the baseline test |
| NULLs in a column go with leaving | Leakage, or a real signal | Not answering the survey *before* the cut-off is a real signal. A value removed *after* the departure is leakage |
| ROC-AUC above about 0.95 | Leakage | Drop the strongest feature and see how far the score falls |
| Great on a random split, poor on a later date | Same people or overlapping windows in both parts | The model items in the checklist |
| `compa_ratio` medians are not 1 | Other peers than the snapshot's | Were leavers or later rates included? |

## Splitting the 200 Days

- Wave 1 has one row per employee, so a split by row is also a split by employee. With waves 1 and 2 together it is not: keep each employee on one side.
- Training on wave 1 and testing on wave 2 is **not** a clean test over time. The wave 1 labels are complete on 2026-04-16, but wave 2 is cut on 2026-02-28, so the model would learn from departures after the prediction date.
- Leavers are a small group. Keep their share equal in both parts, and report how many there are.

## Holdout

The holdout runs from 2026-07-20 to 2026-09-27 (70 days). Two facts decide how churn can be tested there:

- It has no survey wave, and the label windows of both waves end inside the 200 days. Scoring wave 1 or 2 is therefore not a test on the holdout.
- It is shorter than the 90-day label window, so a snapshot cut at its start never gets a complete label.

Before scoring, agree as a team and write in `docs/architecture.md`:

- [ ] The cut-off of the scored snapshot, and which survey it may use.
- [ ] The label window, and that training uses the same length.
- [ ] That the model, its inputs and its threshold are fixed before anyone looks at the holdout.
- [ ] That the scored snapshot has the same columns, types and category values as the training data, and how unseen categories are handled.
