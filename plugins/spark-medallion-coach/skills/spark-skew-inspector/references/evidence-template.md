# Skew evidence template for `docs/architecture.md`

Replace every `<...>`. Paste the table that `summarize_skew.py` prints; do not retype numbers.

```markdown
## Spark shuffle skew analysis (`<table>`: `<skewed key>`)

`<skewed key>` holds about <share>% of the rows of `<table>`.

### Method
<What is joined, which input window, cluster size and shuffle partitions, where the output goes.
Name the script or command that was run.>

### Baseline behaviour
<What the join does with the skewed key, with the records of the largest and the median task.>

### Mitigation: <strategy>
<How it changes the data movement, why you chose it, and why not the other options.>

### Before vs. after
<Paste the script output here: table, source line and verdicts.>

Settings changed between the runs: <list>.

**Limits of this measurement.** <Number of runs, data size, what was not explained,
what the mitigation does not solve.>

### Spark UI screenshots
![Baseline join stage](images/<name>_baseline.png)
![Optimized stage](images/<name>_optimized.png)
```

## Before you publish

- Every number in the text appears in the table, a screenshot or a job log, and you say which.
- Both columns use the same definition of each metric.
- Screenshots show the same application ids as the table.
