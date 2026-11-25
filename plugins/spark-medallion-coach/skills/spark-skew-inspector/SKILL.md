---
name: spark-skew-inspector
description: >-
  TODO scaffold for inspecting Spark History Server stage and task skew metrics
  for crm_events (VIP_CORP_001) and documenting evidence in docs/architecture.md.
  Use when profiling skewed joins or comparing pre/post optimization runs.
---

# Spark Skew Inspector (`TODO` Student Scaffold)

> **Student Exercise (`TODO`):** Turn this scaffold into your profiling runbook for capturing reproducible Spark UI (`http://localhost:18080`) skew evidence in `docs/architecture.md`. Do **not** hardcode join implementation code inside this skill.

## Profiling & Evidence Checklist

1. **Locate Event Logs & Spark History UI**
   - [ ] Confirm `spark-history` container is running and reachable at `http://localhost:18080`.
   - [ ] Confirm `SPARK_EVENT_LOG_DIR` (`/opt/workspace/lakehouse/spark-events`) contains completed application event logs.

2. **Capture Baseline vs. Optimized Metrics for `crm_events`**
   - [ ] Identify the stage joining `crm_events` (`VIP_CORP_001` skew) with `silver_clients`.
   - [ ] Record baseline stage metrics: total stage duration, task duration min / median / p75 / max, and max shuffle read/write bytes per task.
   - [ ] After applying your chosen skew-mitigation strategy in `spark-lakehouse-starter`, re-run on the same input window and record the updated stage/task metrics.

3. **Document Evidence (`docs/architecture.md`)**
   - [ ] *(TODO)* Define the exact markdown table format your team uses in `docs/architecture.md` (before vs. after metrics + Spark UI screenshot links).
   - [ ] *(TODO)* Add an optional read-only script in `./scripts/` that queries the Spark History Server REST API (`/api/v1/applications`) to extract task duration quantiles automatically.
