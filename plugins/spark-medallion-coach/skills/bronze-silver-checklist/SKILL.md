---
name: bronze-silver-checklist
description: >-
  TODO checklist scaffold for validating Bronze metadata columns, Silver
  quarantine patterns, and 14-day sanity check counts against docs/SANITY_CHECKS.md.
  Use when auditing Bronze or Silver Spark jobs on the 14-day slice.
---

# Bronze & Silver Verification Checklist (`TODO` Student Scaffold)

> **Student Exercise (`TODO`):** Customize this checklist into an automated verification workflow (and optional read-only inspection script under `./scripts/`) for your Bronze and Silver Delta tables without embedding transformation solutions here.

## 1. Bronze Layer Verification Checklist

- [ ] Confirm all 10 Landing Zone datasets are ingested without lossy type casting (raw `invoices` date strings and nested `crm_events` / `employee_surveys` JSON preserved).
- [ ] Confirm every Bronze table appends `_batch_date`, `_ingested_at`, and `_source_file`.
- [ ] Verify re-run idempotency: running the same `--batch-date` twice produces identical row counts.
- [ ] Compare 14-day (`2026-01-01` – `2026-01-14`) Bronze row counts against `docs/SANITY_CHECKS.md` Section 1A.

## 2. Silver Layer & Quarantine Checklist

- [ ] Verify invalid records are routed to `silver_quarantine.<table_name>` with `dq_reasons` (`array<string>`) and `_batch_date` rather than silently dropped.
- [ ] Verify valid business edge cases are preserved (negative `invoices.amount` credit notes, `paid_at IS NULL` open invoices, weekend `fx_rates` forward-filled on the calendar spine).
- [ ] Cross-check 14-day Silver & quarantine counts against `docs/SANITY_CHECKS.md` Section 1B.

## 3. Student Extensions (`TODO`)

- [ ] Add exact Delta table paths used in your `spark-lakehouse-starter` `LAKEHOUSE_ROOT` layout.
- [ ] Add a non-solution `./scripts/` helper or checklist table mapping each Silver job to its `pytest` test cases.
