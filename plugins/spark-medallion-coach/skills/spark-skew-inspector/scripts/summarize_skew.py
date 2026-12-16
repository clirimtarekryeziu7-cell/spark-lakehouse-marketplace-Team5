#!/usr/bin/env python3
"""Summarise skew evidence from the Spark History Server REST API (read-only, GET only).

    summarize_skew.py --list                      # find the application ids
    summarize_skew.py BASELINE_ID                 # one run
    summarize_skew.py BASELINE_ID OPTIMIZED_ID    # before / after table for docs/architecture.md

"Measured stages" are the completed stages that read at least half as many records as the
busiest one. Their durations are added up, so a shuffle join (scan stage + join stage) is
compared fairly with a single-stage plan. Task quantiles come from the last of them that has more
than one task, normally the join stage. Check this in the Spark UI and override it with
--baseline-stage or --optimized-stage if needed; a stage you name is added to the measured stages.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from datetime import datetime
from typing import Any

DEFAULT_URL = "http://localhost:18080"
QUANTILES = "0.0,0.5,0.75,1.0"
STATS = ("min", "median", "p75", "max")
HEAVY_SHARE = 0.5
SKEW_RATIO = 3.0
CONFIG_KEYS = ("spark.sql.autoBroadcastJoinThreshold", "spark.sql.adaptive.enabled")
# The History Server parses an event log on the first request for it, which can be slow.
TIMEOUT_SECONDS = 180

Fetch = Callable[[str], Any]


class SkewError(Exception):
    """The evidence cannot be read; the message says what to do."""


def http_fetch(base_url: str, timeout: float = TIMEOUT_SECONDS) -> Fetch:
    """Return a function that GETs `<base_url>/api/v1<path>` as JSON."""
    if urllib.parse.urlsplit(base_url).scheme not in ("http", "https"):
        raise SkewError(f"The History Server URL must start with http:// or https://: {base_url}")
    root = base_url.rstrip("/") + "/api/v1"

    def fetch(path: str) -> Any:
        try:
            with urllib.request.urlopen(root + path, timeout=timeout) as response:
                return json.load(response)
        except urllib.error.HTTPError as error:
            raise SkewError(
                f"History Server answered {error.code} for {path}. Check the application id "
                "with --list."
            ) from error
        except (OSError, ValueError) as error:
            raise SkewError(
                f"Cannot read {base_url} ({error}). Is the spark-history service running "
                "(`docker compose up -d spark-history` in your project)?"
            ) from error

    return fetch


def records(stage: dict[str, Any]) -> int:
    return stage.get("inputRecords", 0) + stage.get("shuffleReadRecords", 0)


def heavy_stages(stages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if not stages:
        raise SkewError(
            "This application has no stages. Its event log may be incomplete, "
            "or the application is still starting."
        )
    completed = [s for s in stages if s.get("status") == "COMPLETE"]
    if not completed:
        raise SkewError(
            "No stage of this application is complete. It may still be running, "
            "it may have failed, or its event log may be incomplete."
        )
    done = [s for s in completed if records(s) > 0]
    if not done:
        raise SkewError("No completed stage read any records in this application.")
    top = max(records(s) for s in done)
    heavy = [s for s in done if records(s) >= HEAVY_SHARE * top]
    return sorted(heavy, key=lambda s: s["stageId"])


def stage_seconds(stage: dict[str, Any]) -> float:
    start, end = (
        datetime.strptime(stage[key], "%Y-%m-%dT%H:%M:%S.%fGMT")
        for key in ("submissionTime", "completionTime")
    )
    return (end - start).total_seconds()


def _quantiles(summary: dict[str, Any], *path: str) -> dict[str, float]:
    value: Any = summary
    for key in path:
        value = value[key]
    return dict(zip(STATS, value, strict=True))


def ratio(values: dict[str, float]) -> float:
    """Largest task compared with the median task."""
    if values["median"]:
        return values["max"] / values["median"]
    return math.inf if values["max"] else 0.0


def summarize(fetch: Fetch, app_id: str, stage_id: int | None = None) -> dict[str, Any]:
    """Collect the skew metrics of one application."""
    base = f"/applications/{urllib.parse.quote(app_id, safe='')}"
    stages = fetch(f"{base}/stages")
    heavy = heavy_stages(stages)
    if stage_id is None:
        # One task cannot show skew, so a final single-task stage (a write) is passed over.
        join = ([s for s in heavy if s["numTasks"] > 1] or heavy)[-1]
    else:
        matches = [s for s in stages if s["stageId"] == stage_id and s["status"] == "COMPLETE"]
        if not matches:
            raise SkewError(f"{app_id} has no completed stage {stage_id}.")
        join = matches[-1]

    def tasks(stage: dict[str, Any]) -> dict[str, Any]:
        path = f"{base}/stages/{stage['stageId']}/{stage['attemptId']}"
        return fetch(f"{path}/taskSummary?quantiles={QUANTILES}")

    # A stage named with --*-stage is measured even if it is small, so the totals include it.
    measured = heavy if join in heavy else sorted([*heavy, join], key=lambda s: s["stageId"])
    summaries = {s["stageId"]: tasks(s) for s in measured}
    task = summaries[join["stageId"]]
    shuffled = join.get("shuffleReadRecords", 0) > 0
    source = ("shuffleReadMetrics", "readRecords") if shuffled else ("inputMetrics", "recordsRead")
    # Only two settings are read from the environment page; the rest may hold secrets.
    properties = dict(fetch(f"{base}/environment").get("sparkProperties", []))
    return {
        "app": app_id,
        "stages": [s["stageId"] for s in measured],
        "join_stage": join["stageId"],
        "tasks": join["numTasks"],
        "config": {key: properties.get(key, "not set") for key in CONFIG_KEYS},
        "seconds": sum(stage_seconds(s) for s in measured),
        # Heavy stages only: this tells whether two runs read the same input.
        "input_records": sum(s.get("inputRecords", 0) for s in heavy),
        "duration_ms": _quantiles(task, "executorRunTime"),
        "records": _quantiles(task, *source),
        "records_source": "shuffle read" if shuffled else "input",
        "shuffle_read": _quantiles(task, "shuffleReadMetrics", "readBytes"),
        "shuffle_write_max": max(
            _quantiles(t, "shuffleWriteMetrics", "writeBytes")["max"] for t in summaries.values()
        ),
        "spill_memory": sum(s.get("memoryBytesSpilled", 0) for s in measured),
        "spill_disk": sum(s.get("diskBytesSpilled", 0) for s in measured),
    }


def size(value: float) -> str:
    if not value:
        return "0"
    for unit, factor in (("GiB", 2**30), ("MiB", 2**20), ("KiB", 2**10)):
        if value >= factor:
            return f"{value / factor:.1f} {unit}"
    return f"{value:.0f} B"


def times(value: float) -> str:
    if math.isinf(value):
        return "median is 0"
    return f"{value:.2f}x" if value < 2 else f"{value:.1f}x"


def _joined(values: dict[str, float]) -> str:
    return " / ".join(f"{values[stat]:,.0f}" for stat in STATS)


ROWS: list[tuple[str, Callable[[dict[str, Any]], str]]] = [
    ("Measured stages", lambda r: ", ".join(map(str, r["stages"]))),
    ("Task metrics from stage", lambda r: f"{r['join_stage']} ({r['tasks']} tasks)"),
    *[(f"`{key}`", lambda r, key=key: r["config"][key]) for key in CONFIG_KEYS],
    ("Stage duration (sum of measured stages)", lambda r: f"{r['seconds']:.1f} s"),
    ("Task duration ms: min / median / p75 / max", lambda r: _joined(r["duration_ms"])),
    ("Task duration, max vs. median", lambda r: times(ratio(r["duration_ms"]))),
    ("Records per task: min / median / p75 / max", lambda r: _joined(r["records"])),
    ("Records per task, max vs. median", lambda r: f"**{times(ratio(r['records']))}**"),
    ("Records counted from", lambda r: r["records_source"]),
    (
        "Shuffle read per task: median / max",
        lambda r: f"{size(r['shuffle_read']['median'])} / {size(r['shuffle_read']['max'])}",
    ),
    ("Shuffle write per task: max", lambda r: size(r["shuffle_write_max"])),
    ("Spill: memory / disk", lambda r: f"{size(r['spill_memory'])} / {size(r['spill_disk'])}"),
]


def markdown(runs: list[dict[str, Any]], labels: list[str]) -> str:
    lines = [
        "| Metric | " + " | ".join(labels) + " |",
        "| :--- |" + " :---: |" * len(runs),
        *[f"| {name} | " + " | ".join(cell(r) for r in runs) + " |" for name, cell in ROWS],
        "",
        "Source: Spark History Server REST API, "
        + "; ".join(f"`{r['app']}`" for r in runs)
        + ". Task duration is executor run time, as in the Spark UI summary.",
    ]
    return "\n".join(lines)


def notes(runs: list[dict[str, Any]], labels: list[str]) -> list[str]:
    out = []
    for run, label in zip(runs, labels, strict=True):
        value = ratio(run["records"])
        if run["tasks"] < 2:
            out.append(f"{label}: CANNOT JUDGE (stage {run['join_stage']} has only one task)")
            continue
        word = "SKEWED" if value > SKEW_RATIO else "balanced"
        out.append(f"{label}: {word} (records max vs. median {times(value)}, limit {SKEW_RATIO}x)")
    if len(runs) == 2:
        before, after = (r["input_records"] for r in runs)
        if abs(before - after) > 0.001 * max(before, after):
            out.append(
                f"WARNING: the runs read different input ({before:,} vs {after:,} records). "
                "Re-run both on the same input window before comparing them."
            )
    return out


def list_applications(fetch: Fetch, limit: int) -> str:
    apps = fetch(f"/applications?limit={int(limit)}")
    if not apps:
        raise SkewError("The History Server has no applications. Check SPARK_EVENT_LOG_DIR.")
    rows = []
    for app in apps:
        attempt = app["attempts"][-1]
        state = "completed" if attempt.get("completed") else "running"
        rows.append(f"{app['id']}  {attempt.get('startTime', '')[:19]}  {state:9}  {app['name']}")
    return "\n".join(rows)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    parser.add_argument("apps", nargs="*", help="baseline id, then optionally the optimized id")
    parser.add_argument("--url", default=os.environ.get("SPARK_HISTORY_URL", DEFAULT_URL))
    parser.add_argument("--list", action="store_true", help="list recent applications")
    parser.add_argument("--limit", type=int, default=20, help="how many to list")
    parser.add_argument("--baseline-stage", type=int)
    parser.add_argument("--optimized-stage", type=int)
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    args = parser.parse_args(argv)
    if not args.list and len(args.apps) not in (1, 2):
        parser.error("give one or two application ids, or --list")
    if len(args.apps) == 1 and args.optimized_stage is not None:
        parser.error("--optimized-stage needs a second application id (the optimized run)")
    return args


def main(argv: list[str] | None = None, fetch: Fetch | None = None) -> int:
    args = parse_args(argv)
    try:
        fetch = fetch or http_fetch(args.url)
        if args.list:
            print(list_applications(fetch, args.limit))
            return 0
        overrides = (args.baseline_stage, args.optimized_stage)
        runs = [summarize(fetch, app, stage) for app, stage in zip(args.apps, overrides)]
    except SkewError as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 2
    except (KeyError, IndexError, TypeError, ValueError) as error:
        print(f"ERROR: unexpected answer from the History Server: {error!r}", file=sys.stderr)
        return 2
    labels = ["Before", "After"] if len(runs) == 2 else ["This run"]
    if args.json:
        print(json.dumps({"runs": runs, "notes": notes(runs, labels)}, indent=2))
    else:
        print(markdown(runs, labels))
        print()
        print("\n".join(notes(runs, labels)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
