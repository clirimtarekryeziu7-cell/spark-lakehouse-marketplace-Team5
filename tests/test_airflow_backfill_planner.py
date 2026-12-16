"""Unit tests for the airflow-backfill-planner skill scripts."""

from __future__ import annotations

import importlib.util
import json
import sys
from datetime import date
from pathlib import Path
from typing import Any

import pytest

SCRIPTS = (
    Path(__file__).resolve().parent.parent
    / "plugins"
    / "dq-and-airflow-ops"
    / "skills"
    / "airflow-backfill-planner"
    / "scripts"
)


def _load(name: str) -> Any:
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


plan = _load("plan_backfill")
runs = _load("check_dag_runs")


# ---------- plan_backfill.py ----------


@pytest.mark.parametrize(
    ("window", "dates", "fx", "surveys"),
    [("slice", 14, 10, 6), ("dev", 200, 142, 16), ("holdout", 70, 50, 0)],
)
def test_windows_match_sanity_checks(window: str, dates: int, fx: int, surveys: int) -> None:
    start, end = plan.WINDOWS[window]
    result = plan.make_plan(start, end, minutes_per_date=30, chunk_days=7)
    assert (result.dates, result.fx_weekdays, result.survey_dates) == (dates, fx, surveys)


def test_chunks_cover_the_range_without_gaps() -> None:
    result = plan.make_plan(date(2026, 1, 1), date(2026, 1, 14), minutes_per_date=30, chunk_days=5)
    assert [(c.start, c.end) for c in result.chunks] == [
        ("2026-01-01", "2026-01-05"),
        ("2026-01-06", "2026-01-10"),
        ("2026-01-11", "2026-01-14"),
    ]
    assert sum(c.dates for c in result.chunks) == 14
    assert "--start-date 2026-01-06 --end-date 2026-01-10" in result.chunks[1].command


def test_estimate_and_rerun_command() -> None:
    result = plan.make_plan(date(2026, 1, 1), date(2026, 7, 19), minutes_per_date=30, chunk_days=7)
    assert result.estimated_hours == 100.0
    assert result.rerun_one_date.endswith("--reset-dagruns -y")


def test_holdout_plan_warns_to_run_on_top_of_the_200_days() -> None:
    start, end = plan.WINDOWS["holdout"]
    notes = " ".join(plan.make_plan(start, end, minutes_per_date=30, chunk_days=7).notes)
    assert "on top of the finished 200 days" in notes
    assert "still rebuild for every date" in notes  # HR Gold is not a no-op after the waves


def test_hr_gold_is_a_no_op_only_before_the_first_wave() -> None:
    before = plan.make_plan(date(2026, 1, 1), date(2026, 1, 8), minutes_per_date=30, chunk_days=7)
    assert "should be no-ops" in " ".join(before.notes)
    after = plan.make_plan(date(2026, 3, 1), date(2026, 3, 7), minutes_per_date=30, chunk_days=7)
    assert "no-ops" not in " ".join(after.notes)


def test_bad_ranges_are_refused(capsys: Any) -> None:
    assert plan.main(["--start", "2026-01-05", "--end", "2026-01-01"]) == 2
    assert "before start" in capsys.readouterr().err
    with pytest.raises(ValueError):
        plan.make_plan(date(2026, 1, 1), date(2026, 1, 2), minutes_per_date=30, chunk_days=0)


def test_bad_options_are_refused(capsys: Any) -> None:
    with pytest.raises(SystemExit):
        plan.main(["--window", "dev", "--end", "2026-02-01"])
    assert "--end only works with --start" in capsys.readouterr().err
    assert plan.main(["--window", "slice", "--minutes-per-date", "-5"]) == 2
    assert "more than 0" in capsys.readouterr().err


def test_cli_json_output(capsys: Any) -> None:
    assert plan.main(["--window", "slice", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["fx_weekdays"] == 10


# ---------- check_dag_runs.py ----------


def _run(day: str, state: str, key: str = "execution_date") -> dict:
    return {"dag_id": "medallion_daily_pipeline", key: f"{day}T00:00:00+00:00", "state": state}


def test_report_sorts_dates_and_waits_while_runs_are_in_progress() -> None:
    observed = [
        _run("2026-01-01", "success"),
        _run("2026-01-02", "failed"),
        _run("2026-01-03", "failed", key="logical_date"),
        _run("2026-01-04", "running"),
    ]
    report = runs.build_report(
        observed, date(2026, 1, 1), date(2026, 1, 6), "dag", "airflow-scheduler"
    )
    assert report.success == ["2026-01-01"]
    assert report.failed == ["2026-01-02", "2026-01-03"]
    assert report.in_progress == ["2026-01-04"]
    assert report.missing == ["2026-01-05", "2026-01-06"]
    assert report.rerun_commands == []  # never start a backfill next to a running one
    text = runs.format_report(report)
    assert "wait for them" in text
    assert "depends_on_past" in text


def test_failed_friday_redoes_only_the_weekend_after_it() -> None:
    # Fri 2026-01-02 failed; Sat and Sun used Thursday's forward-filled FX rates. Monday has its own
    # rates, and SCD2 and Gold are rebuilt from all dates, so Monday is not redone.
    observed = [
        _run("2026-01-01", "success"),
        _run("2026-01-02", "failed"),
        _run("2026-01-03", "success"),
        _run("2026-01-04", "success"),
        _run("2026-01-05", "success"),
    ]
    report = runs.build_report(
        observed, date(2026, 1, 1), date(2026, 1, 5), "dag", "airflow-scheduler"
    )
    assert report.first_problem == "2026-01-02"
    assert report.redo_after_problem == ["2026-01-03", "2026-01-04"]
    assert (report.redo_dates, report.estimated_hours) == (3, 1.5)
    assert report.rerun_commands == [
        "docker compose exec airflow-scheduler airflow dags backfill dag "
        "--start-date 2026-01-02 --end-date 2026-01-04 --reset-dagruns -y"
    ]
    text = runs.format_report(report)
    assert "forward-filled its FX rates: 2026-01-03..2026-01-04" in text
    assert "3 date(s), about 1.5 h at 30 min per date" in text
    assert "Never add --continue-on-failures" in text


def test_a_failed_weekday_before_a_weekday_redoes_only_itself() -> None:
    observed = [_run("2026-01-07", "failed"), _run("2026-01-08", "success")]  # Wed, Thu
    report = runs.build_report(observed, date(2026, 1, 7), date(2026, 1, 8), "dag", "svc", 20)
    assert report.redo_after_problem == []
    assert report.rerun_commands[0].endswith(
        "--start-date 2026-01-07 --end-date 2026-01-07 --reset-dagruns -y"
    )
    assert report.estimated_hours == 0.3


def test_problems_far_apart_get_separate_commands_in_date_order() -> None:
    observed = [_run(f"2026-01-{d:02d}", "success") for d in range(1, 15)]
    observed += [_run("2026-01-13", "failed"), _run("2026-01-06", "failed")]
    observed = [
        r
        for r in observed
        if not (
            r["state"] == "success" and r["execution_date"][:10] in ("2026-01-06", "2026-01-13")
        )
    ]
    report = runs.build_report(observed, date(2026, 1, 1), date(2026, 1, 14), "dag", "svc")
    assert [c.split("--start-date ")[1][:10] for c in report.rerun_commands] == [
        "2026-01-06",
        "2026-01-13",
    ]
    assert report.redo_dates == 2


def test_a_failed_friday_at_the_end_redoes_the_weekend_after_end() -> None:
    observed = [
        _run("2026-01-02", "failed"),
        _run("2026-01-03", "success"),
        _run("2026-01-04", "success"),
    ]
    report = runs.build_report(observed, date(2026, 1, 1), date(2026, 1, 2), "dag", "svc")
    assert report.missing == ["2026-01-01"]
    assert report.redo_after_end == ["2026-01-03", "2026-01-04"]
    assert report.rerun_commands[0].endswith(
        "--start-date 2026-01-01 --end-date 2026-01-04 --reset-dagruns -y"
    )
    assert "Also after --end" in runs.format_report(report)


def test_a_missing_date_also_redoes_the_dates_after_it() -> None:
    observed = [_run("2026-01-01", "success"), _run("2026-01-03", "success")]
    report = runs.build_report(observed, date(2026, 1, 1), date(2026, 1, 3), "dag", "svc")
    assert report.first_problem == "2026-01-02"
    assert report.redo_after_problem == ["2026-01-03"]
    assert report.rerun_commands[0].endswith(
        "--start-date 2026-01-02 --end-date 2026-01-03 --reset-dagruns -y"
    )


def test_a_later_success_beats_an_earlier_failure() -> None:
    observed = [_run("2026-01-02", "failed"), _run("2026-01-02", "success")]
    assert runs.state_by_day(observed) == {"2026-01-02": "success"}


def test_cli_reads_saved_runs_and_exits_1_while_dates_are_left(tmp_path: Path, capsys: Any) -> None:
    saved = tmp_path / "runs.json"
    saved.write_text(json.dumps([_run("2026-01-01", "success")]), encoding="utf-8")
    args = ["--start", "2026-01-01", "--end", "2026-01-02", "--runs-json", str(saved)]
    assert runs.main(args) == 1
    assert "missing" in capsys.readouterr().out
    assert (
        runs.main(["--start", "2026-01-01", "--end", "2026-01-01", "--runs-json", str(saved)]) == 0
    )


def test_runs_saved_by_powershell_5_are_read(tmp_path: Path, capsys: Any) -> None:
    saved = tmp_path / "runs.json"
    # PowerShell 5 `>` writes UTF-16 with a BOM, and Airflow's log lines start with `[` too.
    text = "[2026-12-15 10:00:00,000] {cli.py:1} INFO - Filling up the DagBag\n" + json.dumps(
        [_run("2026-01-01", "success")], indent=2
    )
    saved.write_text(text, encoding="utf-16")
    assert (
        runs.main(["--start", "2026-01-01", "--end", "2026-01-01", "--runs-json", str(saved)]) == 0
    )
    broken = tmp_path / "broken.json"
    broken.write_text("not json", encoding="utf-8")
    assert (
        runs.main(["--start", "2026-01-01", "--end", "2026-01-01", "--runs-json", str(broken)]) == 2
    )
    assert "cannot read" in capsys.readouterr().err


def test_a_failed_saturday_does_not_redo_sunday() -> None:
    # Sunday takes Friday's rate, not Saturday's: only the Saturday itself is redone.
    observed = [
        _run("2026-01-02", "success"),
        _run("2026-01-03", "failed"),
        _run("2026-01-04", "success"),
    ]
    report = runs.build_report(observed, date(2026, 1, 2), date(2026, 1, 4), "dag", "svc")
    assert report.redo_after_problem == []
    assert report.rerun_commands[0].endswith(
        "--start-date 2026-01-03 --end-date 2026-01-03 --reset-dagruns -y"
    )


def test_long_ranges_get_the_runner_and_the_sanity_check() -> None:
    dev = plan.make_plan(
        date(2026, 1, 1),
        date(2026, 7, 19),
        minutes_per_date=30,
        chunk_days=7,
        lakehouse_root="/opt/workspace/lakehouse/backfill",
    )
    assert dev.runner_command is not None
    assert "run_backfill.py --start-date 2026-01-01 --end-date 2026-07-19" in dev.runner_command
    assert dev.runner_command.endswith("--lakehouse-root /opt/workspace/lakehouse/backfill")
    assert dev.sanity_command == (
        "uv run python scripts/check_sanity_counts.py lakehouse/backfill --days 200"
    )
    text = plan.format_plan(dev, 30)
    assert "Start with an empty lakehouse folder." in text
    assert "not Airflow runs" in text


def test_short_ranges_stay_with_airflow() -> None:
    short = plan.make_plan(date(2026, 1, 1), date(2026, 1, 14), minutes_per_date=30, chunk_days=7)
    assert short.runner_command is None
    assert (
        short.sanity_command == "uv run python scripts/check_sanity_counts.py lakehouse --days 14"
    )
    text = plan.format_plan(short, 30)
    assert "run_backfill.py" not in text
    assert "check_sanity_counts.py lakehouse --days 14" in text  # shown without the runner too


def test_the_runner_folder_is_yours_to_name() -> None:
    dev = plan.make_plan(date(2026, 1, 1), date(2026, 7, 19), minutes_per_date=30, chunk_days=7)
    assert dev.runner_command is not None
    assert dev.runner_command.endswith("--lakehouse-root /opt/workspace/lakehouse/<folder>")
    assert dev.sanity_command == (
        "uv run python scripts/check_sanity_counts.py lakehouse/<folder> --days 200"
    )
    # Short ranges run in Airflow's lakehouse/, whatever --lakehouse-root says.
    short = plan.make_plan(
        date(2026, 1, 1),
        date(2026, 1, 14),
        minutes_per_date=30,
        chunk_days=7,
        lakehouse_root="/opt/workspace/lakehouse/mine",
    )
    assert (
        short.sanity_command == "uv run python scripts/check_sanity_counts.py lakehouse --days 14"
    )


def test_holdout_notes_the_first_date_wait_and_the_evaluation_snapshot() -> None:
    holdout = plan.make_plan(
        date(2026, 7, 20), date(2026, 9, 27), minutes_per_date=30, chunk_days=7
    )
    notes = " ".join(holdout.notes)
    assert "--ignore-first-depends-on-past" in notes
    assert "--cutoff-date 2026-07-20 --label-days 70" in notes
    assert "--cutoff-wave 2" not in notes
    assert holdout.sanity_command is None  # SANITY_CHECKS has no holdout counts
    assert "already has the dates before it" in plan.format_plan(holdout, 30)


def test_churn_wave_2_note_once_its_labels_are_loaded() -> None:
    def notes(start: date, end: date) -> str:
        return " ".join(plan.make_plan(start, end, minutes_per_date=30, chunk_days=7).notes)

    assert "--cutoff-wave 2" in notes(date(2026, 1, 1), date(2026, 7, 19))
    assert "--cutoff-wave 2" in notes(date(2026, 6, 1), date(2026, 6, 7))
    assert "--cutoff-wave 2" not in notes(date(2026, 1, 1), date(2026, 5, 27))


def test_the_estimate_names_the_measured_times() -> None:
    notes = " ".join(
        plan.make_plan(date(2026, 1, 8), date(2026, 1, 10), minutes_per_date=30, chunk_days=7).notes
    )
    assert "24-36 min per date" in notes and "3 h 50 min" in notes
