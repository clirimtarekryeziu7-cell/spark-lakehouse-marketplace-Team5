#!/usr/bin/env python3
"""Read-only check of which dates in a range the medallion DAG has run, failed or missed.

It asks Airflow for the DAG's runs (`airflow dags list-runs -o json`, inside the scheduler
container), groups them by logical date, and prints the backfill commands that finish the range,
in date order, with an estimate of their run time.

What a failed or missing date makes wrong: Bronze, Silver facts and Gold are per date or rebuilt
from all dates on every run (SCD2, Gold marts), so they heal when the date is re-run. The one
thing a date hands to the next is the forward-filled `fx_rates`: a weekend (or holiday) takes the
last weekday's rate. So each failed or missing weekday is re-run together with the finished weekend
dates right after it, even past `--end`. Only Airflow runs are seen: dates loaded another way (for
example a range runner) show as missing. Nothing is triggered or changed. Standard library only.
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
DEFAULT_MINUTES_PER_DATE = 30.0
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
    first_problem: str | None = None
    # Finished non-weekday dates after a problem date: they forward-filled its FX rates.
    redo_after_problem: list[str] = field(default_factory=list)
    # Dates after --end that took FX from a problem date at the end of the range.
    redo_after_end: list[str] = field(default_factory=list)
    redo_dates: int = 0
    estimated_hours: float = 0.0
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


def show_ranges(days: Sequence[str]) -> str:
    return ", ".join(a if a == b else f"{a}..{b}" for a, b in ranges(days)) or "none"


def carried_over(problem: str, states: dict[str, str]) -> list[str]:
    """Finished weekend dates right after `problem`: they forward-filled its FX rates."""
    out, day = [], date.fromisoformat(problem)
    if day.weekday() >= 5:
        return out  # a weekend date has no rate of its own: the next days take Friday's
    day += timedelta(1)
    while day.weekday() >= 5 and states.get(day.isoformat()) == "success":
        out.append(day.isoformat())
        day += timedelta(1)
    return out


def build_report(
    runs: Sequence[dict],
    start: date,
    end: date,
    dag: str,
    service: str,
    minutes_per_date: float = DEFAULT_MINUTES_PER_DATE,
) -> RunReport:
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
    problems = sorted(report.failed + report.missing)
    if not problems:
        return report
    report.first_problem = problems[0]
    carry = sorted({d for p in problems for d in carried_over(p, states)} - set(problems))
    report.redo_after_problem = [d for d in carry if d <= report.end]
    report.redo_after_end = [d for d in carry if d > report.end]
    redo = sorted(set(problems) | set(carry))
    report.redo_dates = len(redo)
    report.estimated_hours = round(len(redo) * minutes_per_date / 60, 1)
    if report.in_progress:
        return report  # never start a backfill next to a running one
    base = f"docker compose exec {service} airflow dags backfill {dag}"
    for first, last in ranges(redo):
        # --reset-dagruns re-runs failed and finished dates in the range; missing ones are new.
        report.rerun_commands.append(
            f"{base} --start-date {first} --end-date {last} --reset-dagruns -y"
        )
    return report


def parse_runs(text: str) -> list[dict]:
    """The JSON list in list-runs output, skipping log lines (Airflow's own start with `[` too)."""
    lines = text.splitlines()
    for number, line in enumerate(lines):
        if not line.lstrip().startswith("["):
            continue
        try:
            runs = json.loads("\n".join(lines[number:]))
        except json.JSONDecodeError:
            continue
        if isinstance(runs, list):
            return runs
    if not text.strip():
        return []
    raise ValueError("no JSON list of runs found")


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
    try:
        return parse_runs(proc.stdout), ""
    except ValueError:
        return [], "could not read the JSON from airflow list-runs"


def format_report(report: RunReport, minutes_per_date: float = DEFAULT_MINUTES_PER_DATE) -> str:
    def show(name: str, days: list[str]) -> str:
        return f"  {name:<12}{len(days):>4}  {show_ranges(days)}"

    lines = [
        f"DAG runs {report.start} .. {report.end}",
        show("success", report.success),
        show("failed", report.failed),
        show("in progress", report.in_progress),
        show("missing", report.missing),
    ]
    if report.in_progress:
        lines += [
            "",
            "Dates are still running or queued: wait for them, then run this check again.",
            "If one stays queued, an earlier date failed: dq_silver_gate waits until the previous",
            "date passed it (depends_on_past). Fix and re-run that date first.",
        ]
    elif report.rerun_commands:
        lines += ["", f"First failed or missing date: {report.first_problem}."]
        if report.redo_after_problem:
            lines.append(
                f"Redone too, because they forward-filled its FX rates: "
                f"{show_ranges(report.redo_after_problem)}"
            )
        if report.redo_after_end:
            lines.append(
                f"Also after --end, for the same reason: {show_ranges(report.redo_after_end)}"
            )
        lines += [
            f"To finish, in date order ({report.redo_dates} date(s), about "
            f"{report.estimated_hours:g} h at {minutes_per_date:g} min per date):"
        ]
        lines += [f"  {c}" for c in report.rerun_commands]
        lines += [
            "Read the failed task's log and fix the cause first: a DQ failure fails again on the",
            "same data. Never add --continue-on-failures.",
        ]
    else:
        lines.append("All dates succeeded. Now check counts and DQ results (see the checklist).")
    return "\n".join(lines)


def read_runs_file(path: Path) -> list[dict]:
    """Saved list-runs output; PowerShell 5 `>` writes UTF-16."""
    raw = path.read_bytes()
    encoding = "utf-16" if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig"
    return parse_runs(raw.decode(encoding))


def positive_minutes(text: str) -> float:
    value = float(text)
    if value <= 0:
        raise argparse.ArgumentTypeError("must be more than 0")
    return value


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--start", type=date.fromisoformat, required=True, help="first date")
    parser.add_argument("--end", type=date.fromisoformat, required=True, help="last date")
    parser.add_argument("--project-root", type=Path, default=Path("."), help="starter checkout")
    parser.add_argument("--dag", default=DEFAULT_DAG, help="DAG id")
    parser.add_argument("--service", default=DEFAULT_SERVICE, help="compose service with Airflow")
    parser.add_argument(
        "--minutes-per-date",
        type=positive_minutes,
        default=DEFAULT_MINUTES_PER_DATE,
        help="your measured minutes for one date, for the estimate (default 30)",
    )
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
        try:
            runs = read_runs_file(args.runs_json)
        except (OSError, UnicodeError, ValueError) as exc:  # JSONDecodeError is a ValueError
            print(f"error: cannot read {args.runs_json}: {exc}", file=sys.stderr)
            return 2
    else:
        runs, error = fetch_runs(args.project_root.resolve(), args.dag, args.service)
        if error:
            print(f"error: {error}", file=sys.stderr)
            return 2
    report = build_report(runs, args.start, args.end, args.dag, args.service, args.minutes_per_date)
    print(
        json.dumps(asdict(report), indent=2)
        if args.json
        else format_report(report, args.minutes_per_date)
    )
    return 0 if not (report.failed or report.missing or report.in_progress) else 1


if __name__ == "__main__":
    raise SystemExit(main())
