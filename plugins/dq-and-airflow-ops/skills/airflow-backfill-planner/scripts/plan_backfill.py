#!/usr/bin/env python3
"""Plan an Airflow backfill of the medallion DAG over a date range (read-only, no Airflow calls).

For a range it prints what the course data delivers on those dates (weekday `fx_rates`, survey
waves), an estimate of the run time from your own measured minutes per date, and the backfill
commands split into chunks you can run, check and resume one at a time. Standard library only.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from datetime import date, timedelta

# Course windows (docs/SANITY_CHECKS.md).
WINDOWS = {
    "slice": (date(2026, 1, 1), date(2026, 1, 14)),
    "dev": (date(2026, 1, 1), date(2026, 7, 19)),
    "holdout": (date(2026, 7, 20), date(2026, 9, 27)),
}
# Pulse waves: the only dates with an employee_surveys drop.
SURVEY_WAVES = (
    (date(2026, 1, 9), date(2026, 1, 16)),
    (date(2026, 2, 20), date(2026, 2, 27)),
)
DEFAULT_DAG = "medallion_daily_pipeline"
DEFAULT_SERVICE = "airflow-scheduler"


@dataclass(frozen=True)
class Chunk:
    start: str
    end: str
    dates: int
    command: str


@dataclass(frozen=True)
class Plan:
    start: str
    end: str
    dates: int
    fx_weekdays: int
    weekend_dates: int
    survey_dates: int
    estimated_hours: float
    chunks: list[Chunk]
    rerun_one_date: str
    notes: list[str]


def days(start: date, end: date) -> list[date]:
    return [start + timedelta(n) for n in range((end - start).days + 1)]


def is_survey_date(day: date) -> bool:
    return any(first <= day <= last for first, last in SURVEY_WAVES)


def backfill_command(start: date, end: date, dag: str, service: str, rerun: bool = False) -> str:
    cmd = (
        f"docker compose exec {service} airflow dags backfill {dag} "
        f"--start-date {start.isoformat()} --end-date {end.isoformat()}"
    )
    return cmd + (" --reset-dagruns -y" if rerun else "")


def make_plan(
    start: date,
    end: date,
    *,
    minutes_per_date: float,
    chunk_days: int,
    dag: str = DEFAULT_DAG,
    service: str = DEFAULT_SERVICE,
) -> Plan:
    if end < start:
        raise ValueError("end date is before start date")
    if minutes_per_date <= 0:
        raise ValueError("minutes per date must be more than 0")
    if chunk_days < 1:
        raise ValueError("chunk size must be at least 1 day")
    all_days = days(start, end)
    weekdays = [d for d in all_days if d.weekday() < 5]
    chunks = []
    for i in range(0, len(all_days), chunk_days):
        part = all_days[i : i + chunk_days]
        chunks.append(
            Chunk(
                part[0].isoformat(),
                part[-1].isoformat(),
                len(part),
                backfill_command(part[0], part[-1], dag, service),
            )
        )
    notes = []
    if start > WINDOWS["dev"][1]:
        notes.append(
            "Holdout dates: run them on top of the finished 200 days, never in an empty "
            "lakehouse (Silver history and survey waves come from the dev window)."
        )
    first_wave = SURVEY_WAVES[0][0]
    if end < first_wave:
        notes.append(
            "Before the first survey wave: survey Silver and the HR Gold jobs have nothing to "
            "build yet, so they should be no-ops."
        )
    elif not any(is_survey_date(d) for d in all_days):
        notes.append(
            "No survey wave in this range: survey Silver gets nothing new, but the HR Gold jobs "
            "still rebuild for every date (attrition and churn labels change as dates pass)."
        )
    return Plan(
        start=start.isoformat(),
        end=end.isoformat(),
        dates=len(all_days),
        fx_weekdays=len(weekdays),
        weekend_dates=len(all_days) - len(weekdays),
        survey_dates=sum(is_survey_date(d) for d in all_days),
        estimated_hours=round(len(all_days) * minutes_per_date / 60, 1),
        chunks=chunks,
        rerun_one_date=backfill_command(start, start, dag, service, rerun=True),
        notes=notes,
    )


def format_plan(plan: Plan, minutes_per_date: float) -> str:
    lines = [
        f"Backfill {plan.start} .. {plan.end}: {plan.dates} dates",
        f"  fx_rates expected on {plan.fx_weekdays} weekdays; "
        f"{plan.weekend_dates} weekend dates have none",
        f"  employee_surveys expected on {plan.survey_dates} wave dates",
        f"  estimated time: {plan.estimated_hours} h at {minutes_per_date:g} min per date",
        "",
        f"Run in {len(plan.chunks)} chunk(s); check each with check_dag_runs.py before the next:",
    ]
    lines += [f"  {c.command}" for c in plan.chunks]
    lines += [
        "",
        "Re-run one finished date (replaces it, never duplicates):",
        f"  {plan.rerun_one_date}",
        "",
        "A backfill stops at a failed date, and each date's dq_silver_gate waits for the",
        "date before it. Fix the cause, then run check_dag_runs.py: it prints the dates to",
        "re-run. Never add --continue-on-failures (Gold would quietly miss the failed date).",
    ]
    lines += [f"Note: {n}" for n in plan.notes]
    return "\n".join(lines)


def parse_day(text: str) -> date:
    return date.fromisoformat(text)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--window", choices=sorted(WINDOWS), help="a course window")
    target.add_argument("--start", type=parse_day, help="first date (YYYY-MM-DD)")
    parser.add_argument("--end", type=parse_day, help="last date, with --start")
    parser.add_argument(
        "--minutes-per-date",
        type=float,
        default=30.0,
        help="your measured minutes for one date (default 30)",
    )
    parser.add_argument("--chunk-days", type=int, default=7, help="dates per backfill command")
    parser.add_argument("--dag", default=DEFAULT_DAG, help="DAG id")
    parser.add_argument("--service", default=DEFAULT_SERVICE, help="compose service with Airflow")
    parser.add_argument("--json", action="store_true", help="print the plan as JSON")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.window and args.end is not None:
        parser.error("--end only works with --start; a --window sets its own dates")
    if args.window:
        start, end = WINDOWS[args.window]
    elif args.end is None:
        parser.error("--start needs --end")
    else:
        start, end = args.start, args.end
    try:
        plan = make_plan(
            start,
            end,
            minutes_per_date=args.minutes_per_date,
            chunk_days=args.chunk_days,
            dag=args.dag,
            service=args.service,
        )
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(
        json.dumps(asdict(plan), indent=2)
        if args.json
        else format_plan(plan, args.minutes_per_date)
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
