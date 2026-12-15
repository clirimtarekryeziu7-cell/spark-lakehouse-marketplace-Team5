# DQ Check Names & Traps (Team5)

The source of truth for which rules exist is the table in `docs/architecture.md` §6 of the project checkout. This page only describes how to name a new one and what tends to go wrong.

## 1. Naming Convention

**If another table already has this check, use the same name. Otherwise, pick any clear lower snake_case name.**

Shared names matter because dashboards filter on the exact `check_name`, and because one search should find the same problem on every table. A rule that exists on one table only needs a name that a teammate understands in a log.

Say what is checked, not the table (that is `table_name`) and not the threshold. Shared functions in `dq/checks.py` already set many names for you.

Patterns in use, to look up rather than memorize:

| Pattern | Meaning | Examples |
| :--- | :--- | :--- |
| `not_null_<column>` | No NULL in the column | `not_null_emp_id` |
| `unique_<key columns>` | One row per key | `unique_emp_id_valid_from` |
| `zero_null_<eur column>` | Every row has an EUR amount after conversion | `zero_null_amount_eur` |
| `expected_schema` | Columns and types as documented | |
| `non_empty_partition` | The mandatory batch has rows | |
| `input_not_empty_<input>` | A job's input has rows | `input_not_empty_timesheets` |
| `output_not_empty` | The result has rows | |
| `row_reconciliation` | Rows in = rows out + quarantined | |
| `<subject>_reconciliation` | A total agrees with its source | `hours_reconciliation` |
| `quarantine_ratio` | Share of quarantined rows | |
| `duplicate_rate` | Share of extra copies of the key | |
| `cross_batch_duplicate_<key>` | The key already exists in another batch | `cross_batch_duplicate_ts_id` |
| `unknown_<foreign key>` | Reference to a row that does not exist | `unknown_project_id` |
| `pit_join_<problem>` | Point-in-time join matched none or several | `pit_join_no_version` |
| `corrupt_records`, `row_count` | Malformed source rows; row metric (`INFO`) | |

If none fits, name the rule after the thing that must hold (`survey_date_matches_batch`) or the thing being counted (`zombie_timesheets`).

**Older names that differ.** Do not copy these, and do not rename them casually either: a rename splits the rule's history in `dq_audit_results` and can break a dashboard filter.

| Existing name | A new rule would be called |
| :--- | :--- |
| `orphan_project_id` | `unknown_project_id` |
| `input_not_empty` (no suffix) | `input_not_empty_<input>` |
| `unique_grain` | `unique_<key columns>` |
| `compa_ratio_not_null`, `compa_bucket_not_null` | `not_null_<column>` |

## 2. Traps

| Trap | What happens | How to avoid it |
| :--- | :--- | :--- |
| Two writes for the same table | The audit writer replaces **all** results with the same batch date, layer and `table_name`. A second write deletes the first one's results | Collect every result for a table and write once per run. A separate run of the same table needs its own `table_name` |
| 0 rows | Rate checks pass when `total_count` is 0, so an empty input passes everything | Pair them with an `input_not_empty_*`, `output_not_empty` or `non_empty_partition` rule |
| Misspelled severity | The gate only stops on `ERROR`. Another value is recorded as `FAIL` and the pipeline carries on | Use only `ERROR`, `WARN` or `INFO`. Test that the gate raises |
| Check after write | The bad table is already published when the gate fails | Run `ERROR` rules on the DataFrame before it is written |
| Gate before audit write | The task fails and leaves no record of why | Write the results first, then enforce |
| NULL comparisons | A condition that evaluates to NULL is not counted as a failure | Decide how NULL counts, and test it |
| Missing by design | Weekend `fx_rates` and days without a survey are valid, but look like a failure | Allow the known gap explicitly, and never for other days |
| Ratio against the wrong total | Duplicates counted before or after removal give different ratios | Use the rows the job read for the batch, as every table does |
| A warning that is always on | Nobody looks at it any more | Set the threshold above the known level and document why |
