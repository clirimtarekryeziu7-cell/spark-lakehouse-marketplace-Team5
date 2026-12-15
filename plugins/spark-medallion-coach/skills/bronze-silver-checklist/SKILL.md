---
name: bronze-silver-checklist
description: >-
  Verifies the Bronze and Silver Delta tables of a spark-lakehouse-starter checkout:
  technical metadata columns, raw row counts, unique keys, Silver rules, quarantine reasons,
  no silently lost rows and the reference counts of docs/SANITY_CHECKS.md. Use after
  building or changing a Bronze or Silver job, after a re-run or backfill, or before opening
  or approving a Bronze or Silver PR.
---

# Bronze & Silver Verification Checklist

Read-only checks that nothing went wrong between Landing and Silver. Each `FAIL` means a
table downstream may be wrong.

## Workflow

1. **Build what you want to check** (Bronze, then Silver) for the 14-day slice or the 200 days.

2. **Run the verifier** from the `spark-lakehouse-starter` root, with the reporting service up
   (`docker compose up -d reporting`):

   ```bash
   python /path/to/plugins/spark-medallion-coach/skills/bronze-silver-checklist/scripts/check_bronze_silver.py --project-root .
   ```

   The script needs only the Python standard library. Its DuckDB queries run inside the
   `reporting` container, which mounts `lakehouse/` read-only.

   Useful flags:
   - `--local` runs DuckDB on this machine instead (needs `pip install duckdb`; add
     `--lakehouse <path>` if the lakehouse is elsewhere).
   - `--service` / `--container-lakehouse` if your compose service or mount path differs.
   - `--json` for a CI job or a PR comment.

   Exit status is `0` when no check fails, `1` when at least one does, and `2` when the lakehouse
   could not be checked at all (no Docker, the `reporting` service is not running, or the probe
   timed out). A `2` is not a pass: nothing was checked.

3. **Read the result.** A missing Bronze dataset fails. A Silver table that is not built yet,
   and a count with no reference for the loaded window, show as `SKIP`. A `SKIP` is not a
   pass: say in your PR what was skipped.

4. **Explain each `FAIL`** with [the checklist](./references/checklist.md).

5. **Check what the script cannot:** the manual items in the checklist.

6. **Record the evidence.** Paste the summary line (`N PASS, N FAIL, N WARN, N SKIP`) into
   `docs/qa_verification.md` with the batch date and commit.

## Scope

Gold marts and reporting belong to `gold-kpi-verifier`; the local stack and landing files
belong to `stack-doctor`. This skill does not build or change any table.

## References & Scripts

- Verifier: [check_bronze_silver.py](./scripts/check_bronze_silver.py)
- Meaning of each check, failure causes and manual checks: [checklist.md](./references/checklist.md)
