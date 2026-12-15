# Bronze & Silver checklist

## 1. Automated checks

| Check | Tables | Usual cause of a `FAIL` |
| :--- | :--- | :--- |
| `metadata_columns`, `metadata_filled` | Bronze (10) | A job writes without adding `_batch_date`, `_ingested_at`, `_source_file` |
| `row_count` | Bronze, some Silver | More rows: a re-run appended instead of replacing. Fewer: a day or file was not loaded |
| `raw_dates_kept` | `bronze/invoices` | Bronze parsed or cast the dates; it must keep the delivered text |
| `unique_key` | Silver | Dedup missing or keyed on the wrong columns |
| `no_silent_loss` | Silver tables with one row per raw row | Rows filtered or deduplicated without going to quarantine |
| `invalid_rows_removed`, `enps_in_range`, `scores_in_range` | Silver | A quarantine rule is missing |
| `one_current_version`, `no_overlapping_versions`, `version_count` | `silver_employees_scd2` | SCD Type 2 intervals built wrongly |
| `no_null_rate`, `calendar_spine` | `silver_fx_rates_daily` | Weekends not forward-filled on a calendar spine |
| `orphans_quarantined`, `credit_notes_kept`, `open_invoices_kept` | `silver_invoices` | Valid edge cases dropped, or orphans let through |
| `vip_skew_events` | `silver_crm_events` | Events lost in the client join |
| `reasons_recorded` | Quarantine | A row was quarantined without saying why |

Reference counts apply when the last `_batch_date` is `2026-01-14` (14-day slice) or
`2026-07-19` (200 days). For any other window, such as the holdout, the counts are skipped and
the rules still run.

The counts are those of this course's dataset (`docs/SANITY_CHECKS.md` §1). The column names
are the ones this team used; a table with other names shows the check as `SKIP` or as a
query error. Adjust `build_checks` in the script.

## 2. Manual checks

- [ ] Re-run one `batch_date` for a Bronze and a Silver job, then run the verifier again: the
      counts must not change.
- [ ] Open a few quarantined rows and check that the reason is right.
- [ ] `lakehouse/dq/dq_audit_results` has rows for every Silver job you ran.
