# SCD2 Conventions & Edge Cases (Team5)

The source of truth is `docs/architecture.md` §3 (design) and §6 (DQ rules) in the project checkout. If this page disagrees with it, trust the project and fix this page.

## 1. Interval Convention

| Decision | Team5 choice | Audit flag |
| :--- | :--- | :--- |
| Interval | Closed: `valid_to` is the last valid day | `--interval closed` (default) |
| Open end | `9999-12-31`, never `NULL` | `--open-end 9999-12-31` (default) |
| Adjacent versions | `valid_to` is the day before the next `valid_from` | `contiguous_history` |
| `is_current` | Latest version **in Bronze**, not "as of the batch date" | `current_matches_open_end` |
| Tracked attributes | `department`, `role`, `hourly_rate_eur`, `is_active`, `termination_date`, `churn_type` | `--tracked` (default) |

A table with half-open intervals or a `NULL` open end needs `--interval half-open` or `--open-end null`. Auditing with the wrong convention gives misleading results, so confirm it first.

## 2. Boundary Mistakes in Point-in-Time Joins

| Mistake | Symptom |
| :--- | :--- |
| Closed-interval join on a half-open table | A fact dated on a change day matches two versions, so hours and labor cost double |
| Half-open join on a closed table | A fact dated on a version's last day matches nothing, so its cost disappears |
| Filtering on `is_current` instead of the fact's date | Old work is priced at today's rate, and ML features see the future |
| Inner join with no unmatched count | Facts dated before an employee's first snapshot vanish silently |

## 3. Expected Counts (`docs/SANITY_CHECKS.md`)

| Window | Employees | Versions |
| :--- | ---: | ---: |
| 14-day slice (`2026-01-01` – `2026-01-14`) | 1,200 | 1,204 |
| 200-day dataset (`2026-01-01` – `2026-07-19`) | 1,200 | 1,399 |

The 14-day version count is the team's own cross-check, recorded in `docs/qa_verification.md` §2. The holdout has no published count, so leave `--expect-versions` out there.

## 4. Edge Cases and the Tests That Cover Them

Tests are in `tests/test_hr_silver_scd2.py` in the project. "Not seen" refers to the 200-day data; the holdout may differ.

| Edge case | Expected behaviour | Seen in the data? | Test |
| :--- | :--- | :--- | :--- |
| Unchanged consecutive snapshots | Collapsed into one version | Yes | `test_scd2_versions_and_closed_intervals` |
| Value changes and later reverts (A → B → A) | Three versions | Covered by the test | `test_scd2_versions_and_closed_intervals` |
| Departure | `is_active`, `termination_date` and `churn_type` change together in one version | 113 departures | `test_scd2_versions_and_closed_intervals` |
| Same employee twice in one snapshot | One copy kept by a deterministic rule, the rest quarantined | Not seen | `test_duplicate_pick_is_independent_of_row_order` |
| Invalid snapshot row | Quarantined; the previous version stays open across that day | Not seen | `test_invalid_snapshot_is_quarantined_not_versioned` |
| Only an untracked attribute changes | No new version; a WARN check counts it | Not seen | `test_negative_distance_quarantined_and_untracked_change_warned` |
| Any date re-run, in any order | Identical history | Covered by the test | `test_rerun_any_date_gives_identical_history` |
| An ERROR check fails | The published table stays untouched | Covered by the test | `test_failed_gate_keeps_published_history` |
