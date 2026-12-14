#!/usr/bin/env python3
"""Read-only check of which dates in a range the medallion DAG has run, failed or missed.

It asks Airflow for the DAG's runs (`airflow dags list-runs -o json`, inside the scheduler
container), groups them by logical date, and prints the dates to re-run as ready backfill
commands. Nothing is triggered or changed. Standard library only.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field
from datetime import date, timedelta
from pathlib import Path

DEFAULT_DAG = "medallion_daily_pipeline"
DEFAULT_SERVICE = "airflow-scheduler"
# If a date has several runs, the most decisive state wins.
STATE_ORDER = ("success", "running", "queued", "failed")


@dataclass
class RunReport:
    start: str
    end: str
    success: list[str] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)
    in_progress: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)
    rerun_commands: list[str] = field(default_factory=list)


def logical_day(run: dict) -> str | None:
    """The run's logical date as YYYY-MM-DD (Airflow 2 calls it execution_date or logical_date)."""
    value = run.get("logical_date") or run.get("execution_date") or ""
    return value[:10] or None


def state_by_day(runs: Sequence[dict]) -> dict[str, str]:
    best: dict[str, str] = {}
    for run in runs:
        day, state = logical_day(run), (run.get("state") or "").lower()
        if not day or state not in STATE_ORDER:
            continue
        if day not in best or STATE_ORDER.index(state) < STATE_ORDER.index(best[day]):
            best[day] = state
    return best


def ranges(days: Sequence[str]) -> list[tuple[str, str]]:
    """Consecutive dates merged into (first, last) ranges."""
    out: list[tuple[str, str]] = []
    for text in sorted(days):
        day = date.fromisoformat(text)
        if out and date.fromisoformat(out[-1][1]) + timedelta(1) == day:
            out[-1] = (out[-1][0], text)
        else:
            out.append((text, text))
    return out


def build_report(runs: Sequence[dict], start: date, end: date, dag: str, service: str) -> RunReport:
    states = state_by_day(runs)
    report = RunReport(start.isoformat(), end.isoformat())
    day = start
    while day <= end:
        text, state = day.isoformat(), states.get(day.isoformat())
        if state == "success":
            report.success.append(text)
        elif state == "failed":
            report.failed.append(text)
        elif state in ("running", "queued"):
            report.in_progress.append(text)
        else:
            report.missing.append(text)
        day += timedelta(1)
    base = f"docker compose exec {service} airflow dags backfill {dag}"
    for first, last in ranges(report.failed):
        report.rerun_commands.append(
            f"{base} --start-date {first} --end-date {last} --reset-dagruns -y"
        )
    for first, last in ranges(report.missing):
        report.rerun_commands.append(f"{base} --start-date {first} --end-date {last}")
    return report


def fetch_runs(project_root: Path, dag: str, service: str) -> tuple[list[dict], str]:
    cmd = [
        "docker", "compose", "exec", "-T", service,
        "airflow", "dags", "list-runs", "-d", dag, "-o", "json",
    ]  # fmt: skip
    try:
        proc = subprocess.run(
            cmd, cwd=project_root, capture_output=True, text=True, timeout=180, check=False
        )
    except FileNotFoundError:
        return [], "docker not found: start Docker Desktop, or pass --runs-json"
    except subprocess.TimeoutExpired:
        return [], "airflow did not answer within 3 minutes"
    if proc.returncode != 0:
        last = (proc.stderr or proc.stdout).strip().splitlines()[-1:] or ["unknown error"]
        return [], f"airflow list-runs failed: {last[0][:300]}"
    text = proc.stdout[proc.stdout.find("[") :] if "[" in proc.stdout else "[]"
    try:
        return json.loads(text), ""
    except json.JSONDecodeError:
        return [], "could not read the JSON from airflow list-runs"


def format_report(report: RunReport) -> str:
    def show(name: str, days: list[str]) -> str:
        spans = ", ".join(a if a == b else f"{a}..{b}" for a, b in ranges(days)) or "none"
        return f"  {name:<12}{len(days):>4}  {spans}"

    lines = [
        f"DAG runs {report.start} .. {report.end}",
        show("success", report.success),
        show("failed", report.failed),
        show("in progress", report.in_progress),
        show("missing", report.missing),
    ]
    if report.rerun_commands:
        lines += ["", "To finish the range (failed dates are reset, missing ones are new):"]
        lines += [f"  {c}" for c in report.rerun_commands]
    else:
        lines.append("All dates succeeded. Now check counts and DQ results (see the checklist).")
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--start", type=date.fromisoformat, required=True, help="first date")
    parser.add_argument("--end", type=date.fromisoformat, required=True, help="last date")
    parser.add_argument("--project-root", type=Path, default=Path("."), help="starter checkout")
    parser.add_argument("--dag", default=DEFAULT_DAG, help="DAG id")
    parser.add_argument("--service", default=DEFAULT_SERVICE, help="compose service with Airflow")
    parser.add_argument(
        "--runs-json", type=Path, help="read saved `airflow dags list-runs -o json` output instead"
    )
    parser.add_argument("--json", action="store_true", help="print the report as JSON")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.end < args.start:
        print("error: end date is before start date", file=sys.stderr)
        return 2
    if args.runs_json:
        runs = json.loads(args.runs_json.read_text(encoding="utf-8"))
    else:
        runs, error = fetch_runs(args.project_root.resolve(), args.dag, args.service)
        if error:
            print(f"error: {error}", file=sys.stderr)
            return 2
    report = build_report(runs, args.start, args.end, args.dag, args.service)
    print(json.dumps(asdict(report), indent=2) if args.json else format_report(report))
    return 0 if not (report.failed or report.missing or report.in_progress) else 1


if __name__ == "__main__":
    raise SystemExit(main())
