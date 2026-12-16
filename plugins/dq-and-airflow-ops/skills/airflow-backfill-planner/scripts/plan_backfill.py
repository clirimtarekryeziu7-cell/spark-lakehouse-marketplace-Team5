#!/usr/bin/env python3
"""Plan an Airflow backfill of the medallion DAG over a date range (read-only, no Airflow calls).

For a range it prints what the course data delivers on those dates (weekday `fx_rates`, survey
waves), an estimate of the run time from your own measured minutes per date, and the backfill
commands split into chunks you can run, check and resume one at a time. For long ranges it also
prints the `run_backfill.py` command (the same jobs and gates in one Spark session, runbook §4),
and the manual steps the DAG does not do: churn wave 2 and the holdout evaluation snapshot.
Standard library only.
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
# Above this many dates, Airflow is too slow (one Spark start per task): use run_backfill.py.
RUNNER_FROM_DATES = 15
# run_backfill.py needs its own folder, never Airflow's lakehouse/ (runbook §4); you name it.
RUNNER_ROOT_PLACEHOLDER = "/opt/workspace/lakehouse/<folder>"
# Churn wave 2 labels are known for everyone once this date is loaded (runbook §4).
WAVE_2_LABELS_COMPLETE = date(2026, 5, 28)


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
    runner_command: str | None
    sanity_command: str | None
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


def runner_command(start: date, end: date, lakehouse_root: str) -> str:
    return (
        'docker compose run --rm --no-deps -e SPARK_MASTER_URL="local[8]" spark-master python3 '
        "/opt/workspace/spark_jobs/run_backfill.py "
        f"--start-date {start.isoformat()} --end-date {end.isoformat()} --driver-memory 6g "
        f"--lakehouse-root {lakehouse_root}"
    )


def sanity_command(start: date, end: date, host_lakehouse: str) -> str | None:
    """check_sanity_counts.py knows the first 14 and the first 200 days only."""
    for days_count, (first, last) in ((14, WINDOWS["slice"]), (200, WINDOWS["dev"])):
        if start == first and end == last:
            return (
                f"uv run python scripts/check_sanity_counts.py {host_lakehouse} --days {days_count}"
            )
    return None


def make_plan(
    start: date,
    end: date,
    *,
    minutes_per_date: float,
    chunk_days: int,
    dag: str = DEFAULT_DAG,
    service: str = DEFAULT_SERVICE,
    lakehouse_root: str | None = None,
) -> Plan:
    if end < start:
        raise ValueError("end date is before start date")
    if minutes_per_date <= 0:
        raise ValueError("minutes per date must be more than 0")
    if chunk_days < 1:
        raise ValueError("chunk size must be at least 1 day")
    all_days = days(start, end)
    use_runner = len(all_days) >= RUNNER_FROM_DATES
    runner_root = lakehouse_root or RUNNER_ROOT_PLACEHOLDER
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
    notes = [
        "The estimate is only as good as your minutes per date. Measured in this project: "
        "24-36 min per date in Airflow on Jan 8-10 (almost empty lakehouse), but 3 h 50 min "
        "for Jul 19 on the full 200 days on Windows. Time one late date before a long range."
    ]
    if start > WINDOWS["dev"][1]:
        notes.append(
            "Holdout dates: run them on top of the finished 200 days, never in an empty "
            "lakehouse (Silver history and survey waves come from the dev window). If the "
            "latest Airflow run before the first holdout date did not succeed, that date waits "
            "forever: check list-runs, then add --ignore-first-depends-on-past (-I) to the "
            "first holdout backfill."
        )
    if start <= WAVE_2_LABELS_COMPLETE <= end or (
        start > WAVE_2_LABELS_COMPLETE and start <= WINDOWS["dev"][1]
    ):
        notes.append(
            "Churn wave 2 is not built by the DAG: once 2026-05-28 is loaded, run "
            "build_employee_churn_features.py by hand with --cutoff-wave 2 and the last loaded "
            "date as --batch-date (runbook §3-4)."
        )
    if start <= WINDOWS["holdout"][1] <= end:
        notes.append(
            "After the holdout is loaded, build the evaluation snapshot by hand: "
            "build_employee_churn_features.py --batch-date 2026-09-27 --cutoff-date 2026-07-20 "
            "--label-days 70, then train with --test-cutoff 2026-07-20 (runbook, churn model)."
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
        runner_command=runner_command(start, end, runner_root) if use_runner else None,
        # The runner loads into its own folder; Airflow into the project's lakehouse/.
        # Short ranges run in Airflow, which always uses the project's lakehouse/.
        sanity_command=sanity_command(
            start, end, _host_path(runner_root) if use_runner else "lakehouse"
        ),
        notes=notes,
    )


def _host_path(lakehouse_root: str) -> str:
    """The lakehouse folder as seen from the project folder on your machine."""
    prefix = "/opt/workspace/"
    return lakehouse_root[len(prefix) :] if lakehouse_root.startswith(prefix) else lakehouse_root


def format_plan(plan: Plan, minutes_per_date: float) -> str:
    lines = [
        f"Backfill {plan.start} .. {plan.end}: {plan.dates} dates",
        f"  fx_rates expected on {plan.fx_weekdays} weekdays; "
        f"{plan.weekend_dates} weekend dates have none",
        f"  employee_surveys expected on {plan.survey_dates} wave dates",
        f"  estimated time: {plan.estimated_hours} h at {minutes_per_date:g} min per date",
        "",
    ]
    if plan.runner_command:
        lines += [
            f"{plan.dates} dates is a long range for Airflow. Faster: run_backfill.py, the same",
            "jobs and DQ gates in one Spark session (about 2 h for 200 dates on a MacBook Air M4,",
            "3-6 min per date on a 4-core laptop).",
            (
                "Start with an empty lakehouse folder."
                if plan.start == WINDOWS["dev"][0].isoformat()
                else "Run it on the lakehouse that already has the dates before it."
            ),
            "After a stop, run the same command again: finished dates are skipped.",
            "It loads into its own folder (--lakehouse-root), never Airflow's lakehouse/; put the",
            "holdout into the same folder as the dates before it.",
            f"  {plan.runner_command}",
        ]
        if plan.sanity_command:
            lines += ["Then check it against SANITY_CHECKS:", f"  {plan.sanity_command}"]
        lines += [
            "Dates loaded this way are not Airflow runs: check_dag_runs.py shows them as missing.",
            "",
            "Or with Airflow:",
        ]
    lines += [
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
    if plan.sanity_command and not plan.runner_command:
        lines += [
            "",
            "When it is done, check it against SANITY_CHECKS:",
            f"  {plan.sanity_command}",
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
    parser.add_argument(
        "--lakehouse-root",
        help="folder inside the container that run_backfill.py loads into "
        "(never Airflow's own lakehouse/; without it the command shows "
        f"{RUNNER_ROOT_PLACEHOLDER} to fill in)",
    )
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
            lakehouse_root=args.lakehouse_root,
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
