"""Unit tests for the bronze-silver-checklist skill script (`check_bronze_silver.py`)."""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPT = (
    REPO_ROOT
    / "plugins"
    / "spark-medallion-coach"
    / "skills"
    / "bronze-silver-checklist"
    / "scripts"
    / "check_bronze_silver.py"
)


def _load() -> Any:
    spec = importlib.util.spec_from_file_location("check_bronze_silver", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


skill = _load()


def find(table: str, name: str) -> Any:
    return next(c for c in skill.CHECKS if c.table == table and c.name == name)


def test_checks_are_well_formed() -> None:
    keys = [(c.table, c.name) for c in skill.CHECKS]
    assert len(keys) == len(set(keys))
    for check in skill.CHECKS:
        assert check.rule
        assert check.severity in {"FAIL", "WARN"}
        for name, _ in check.uses:
            assert "{" + name + "}" in check.sql
        if "{q}" in check.sql:
            assert check.quarantine


def test_probe_is_valid_python() -> None:
    compile(skill.build_probe("/some/root"), "probe", "exec")


def test_must_be_zero_checks() -> None:
    check = find("silver/silver_clients", "no_silent_loss")
    assert skill.judge(check, {"value": 0}, None).status == "PASS"
    assert skill.judge(check, {"value": 1}, None).status == "FAIL"


def test_reference_counts_depend_on_the_window() -> None:
    check = find("bronze/crm_events", "row_count")
    assert skill.judge(check, {"value": 42_507}, "14d").status == "PASS"
    assert skill.judge(check, {"value": 601_497}, "200d").status == "PASS"
    doubled = skill.judge(check, {"value": 85_014}, "14d")
    assert (doubled.status, doubled.detail) == ("FAIL", "expected 42507")


def test_unknown_window_is_skipped_not_failed() -> None:
    result = skill.judge(find("bronze/crm_events", "row_count"), {"value": 5}, None)
    assert result.status == "SKIP"
    assert "no reference count" in result.detail


def test_range_expectation() -> None:
    check = find("silver/silver_timesheets", "row_count")
    for value, status in ((26_708, "FAIL"), (26_709, "PASS"), (26_711, "PASS"), (26_712, "FAIL")):
        assert skill.judge(check, {"value": value}, "14d").status == status


def test_missing_table_fails_for_bronze_and_skips_for_silver() -> None:
    row = {"missing": ["x"]}
    assert skill.judge(find("bronze/clients", "row_count"), row, "14d").status == "FAIL"
    assert skill.judge(find("silver/silver_clients", "row_count"), row, "14d").status == "SKIP"


def test_errors_and_missing_results_fail() -> None:
    check = find("silver/silver_clients", "unique_key")
    assert skill.judge(check, None, "14d").status == "FAIL"
    assert skill.judge(check, {"error": "boom"}, "14d").status == "FAIL"


def test_interpret_reads_the_window_line() -> None:
    check = find("bronze/clients", "row_count")
    lines = [
        "noise",
        json.dumps({"last_batch_date": "2026-01-14"}),
        json.dumps({"table": check.table, "name": check.name, "value": 300}),
    ]
    assert [r.status for r in skill.interpret(lines, [check])] == ["PASS"]


def test_a_probe_that_cannot_run_exits_with_two(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Exit 2 means nothing was checked, so a CI job can tell it from a failed check (1)."""
    monkeypatch.setattr(skill, "run_probe", lambda *a, **k: ([], "no docker"))
    assert skill.main(["--project-root", str(tmp_path)]) == 2
    captured = capsys.readouterr()
    assert "Cannot check the lakehouse: no docker" in captured.err
    assert "FAIL" not in captured.out


def test_a_failed_check_still_exits_with_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    broken = json.dumps({"table": "bronze/clients", "name": "row_count", "error": "boom"})
    monkeypatch.setattr(skill, "run_probe", lambda *a, **k: ([broken], ""))
    assert skill.main(["--project-root", str(tmp_path)]) == 1


def _run_probe(root: Path, checks: list[Any]) -> list[Any]:
    proc = subprocess.run(
        [sys.executable, "-"],
        input=skill.build_probe(str(root), checks),
        env={"BSC_SCAN": "parquet", "PATH": "/usr/bin:/bin"},
        capture_output=True,
        text=True,
        check=True,
    )
    return skill.interpret(proc.stdout.splitlines(), checks)


def test_queries_catch_silent_loss_and_duplicates(tmp_path: Path) -> None:
    duckdb = pytest.importorskip("duckdb")

    def write(rel: str, select: str) -> None:
        folder = tmp_path / rel
        folder.mkdir(parents=True)
        duckdb.sql(f"COPY ({select}) TO '{folder}/part.parquet' (FORMAT PARQUET)")

    write("bronze/clients", "SELECT * FROM (VALUES ('A'), ('B'), ('C')) t(client_id)")
    write("silver/silver_clients", "SELECT * FROM (VALUES ('A'), ('A')) t(client_id)")
    checks = [
        find("silver/silver_clients", "unique_key"),
        find("silver/silver_clients", "no_silent_loss"),  # no quarantine table: read as empty
    ]
    assert [(r.status, r.value) for r in _run_probe(tmp_path, checks)] == [
        ("FAIL", 1),
        ("FAIL", 1),
    ]


def test_overlap_check_catches_equal_starts_but_not_adjacent_versions(tmp_path: Path) -> None:
    duckdb = pytest.importorskip("duckdb")
    folder = tmp_path / "silver/silver_employees_scd2"
    folder.mkdir(parents=True)
    versions = """
        ('E1', DATE '2026-01-01', DATE '2026-01-31'),
        ('E1', DATE '2026-02-01', DATE '2026-12-31'),  -- adjacent: fine
        ('E2', DATE '2026-01-01', DATE '2026-03-31'),
        ('E2', DATE '2026-01-01', DATE '2026-12-31'),  -- same start as the line above
        ('E3', DATE '2026-01-01', DATE '2026-06-30'),
        ('E3', DATE '2026-03-01', DATE '2026-12-31')   -- starts before the first one ends
    """
    duckdb.sql(
        f"COPY (SELECT * FROM (VALUES {versions}) t(emp_id, valid_from, valid_to)) "
        f"TO '{folder}/part.parquet' (FORMAT PARQUET)"
    )
    check = find("silver/silver_employees_scd2", "no_overlapping_versions")
    [result] = _run_probe(tmp_path, [check])
    assert (result.status, result.value) == ("FAIL", 2)  # E2 and E3; E1 is not counted
