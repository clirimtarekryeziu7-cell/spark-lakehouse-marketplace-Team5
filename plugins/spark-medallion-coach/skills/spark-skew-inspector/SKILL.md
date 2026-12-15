---
name: spark-skew-inspector
description: >-
  Collect Spark data-skew evidence from the History Server for the crm_events join
  (VIP_CORP_001): stage durations, task quantiles, records and shuffle bytes per task, and a
  before/after table for docs/architecture.md. Use when profiling a skewed join, comparing
  runs before and after an optimization, or checking the skew numbers in the documentation.
---

# Spark Skew Inspector

Turns two finished Spark runs (baseline and optimized) into evidence that can be checked.
It only reads: the script sends GET requests to the History Server and changes nothing.
Which mitigation to use is your decision; this skill measures its effect.

## 1. Check that the event logs are there

- [ ] The `spark-history` service of your project is running (`docker compose ps`).
- [ ] `http://localhost:18080` lists completed applications.
- [ ] Both runs wrote event logs to `SPARK_EVENT_LOG_DIR`.

## 2. Make two comparable runs

- [ ] Run the baseline and the optimized version on the **same input window**.
- [ ] Change only the thing you are testing, and note the settings you changed.
- [ ] Keep the two application ids.

## 3. Read the metrics

Run the script from this skill's folder. It needs Python 3.11+ and no packages.

```bash
python3 scripts/summarize_skew.py --list
```

```bash
python3 scripts/summarize_skew.py <baseline-app-id> <optimized-app-id>
```

The first request for a large event log can take a minute or two. Use `--url` or
`SPARK_HISTORY_URL` if the server is not on `localhost:18080`, and `--json` for raw values.

[`summarize_skew.py`](./scripts/summarize_skew.py) picks the stages itself: every completed
stage with at least half as many records as the busiest one. It adds up their durations and
takes task quantiles from the last one that has more than one task. A job with many large
stages (a full pipeline run) is hard to judge this way: profile a run that does only the join.

- [ ] Open that stage in the Spark UI and confirm it is the join (or the stage that replaced
      it). If not, pass `--baseline-stage N` or `--optimized-stage N`.

## 4. Judge the result

- [ ] **Judge skew by records and bytes per task**, not by time alone. With tasks of a few
      hundred milliseconds, start-up noise can give a high duration ratio on balanced data.
- [ ] Records max vs. median above 3x is reported as `SKEWED`. This limit is a rule of thumb.
- [ ] No input warning is printed (both runs read the same number of records).
- [ ] Spill and shuffle sizes moved the way your explanation says they should.
- [ ] If one number got worse, say so and give the reason, or say that you do not know it.

## 5. Write it down

- [ ] A stage you name with `--*-stage` also counts in the measured stages, duration and spill.
- [ ] Copy the table into `docs/architecture.md` using
      [`evidence-template.md`](./references/evidence-template.md).
- [ ] Add a Spark UI screenshot of the measured stage for each run.
- [ ] Write the application ids next to the table, so a reader can check the numbers.

## Limits

- One run per strategy is not a timing benchmark; repeat runs before claiming a speed-up.
- Stage selection is a heuristic, and a plan with several large joins needs `--*-stage`.
- Wall-clock time of the whole action is not in the output; take it from your job's log.
- Event logs are local files. If they are deleted, the numbers cannot be reproduced.
