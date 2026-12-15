"""Unit tests for `plugins/spark-medallion-coach/skills/scd2-audit/scripts/audit_scd2.py`."""

from __future__ import annotations

import importlib.util
import io
import json
import sys
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
AUDIT_PATH = (
    REPO_ROOT
    / "plugins"
    / "spark-medallion-coach"
    / "skills"
    / "scd2-audit"
    / "scripts"
    / "audit_scd2.py"
)
HEADER = "emp_id,valid_from,valid_to,is_current,department,hourly_rate_eur"
OPEN = "9999-12-31"
TRACKED = ("department", "hourly_rate_eur")


def _load_audit() -> Any:
    spec = importlib.util.spec_from_file_location("audit_scd2", AUDIT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


audit_scd2 = _load_audit()


def _statuses(*lines: str, **convention: Any) -> dict[str, str]:
    """Audit CSV `lines` and return `{check name: status}`."""
    rules = audit_scd2.Convention(**{"tracked": TRACKED, **convention})
    rows = audit_scd2.read_rows([HEADER, *lines], rules)
    return {item.name: item.status for item in audit_scd2.audit(rows, rules)}


def _hits(statuses: dict[str, str]) -> set[str]:
    return {name for name, status in statuses.items() if status in ("WARN", "FAIL")}


def test_valid_closed_history_has_no_findings() -> None:
    statuses = _statuses(
        "E1,2026-01-01,2026-01-04,false,Data,50",
        f"E1,2026-01-05,{OPEN},true,Data,60",
        f"E2,2026-01-01,{OPEN},true,Sales,40",
    )
    assert _hits(statuses) == set()


def test_row_order_does_not_matter() -> None:
    statuses = _statuses(
        f"E1,2026-01-05,{OPEN},true,Data,60",
        "E1,2026-01-01,2026-01-04,false,Data,50",
    )
    assert _hits(statuses) == set()


def test_shared_boundary_day_is_an_overlap_only_when_closed() -> None:
    lines = ("E1,2026-01-01,2026-01-05,false,Data,50", f"E1,2026-01-05,{OPEN},true,Data,60")
    assert _hits(_statuses(*lines)) == {"no_overlaps"}
    assert _hits(_statuses(*lines, interval="half-open")) == set()


def test_closed_table_audited_as_half_open_shows_gaps() -> None:
    statuses = _statuses(
        "E1,2026-01-01,2026-01-04,false,Data,50",
        f"E1,2026-01-05,{OPEN},true,Data,60",
        interval="half-open",
    )
    assert statuses["contiguous_history"] == "FAIL"
    assert statuses["no_overlaps"] == "PASS"


def test_overlap_with_a_non_adjacent_version_is_found() -> None:
    # The third version clears the second one, but still sits inside the first.
    rules = audit_scd2.Convention(tracked=TRACKED)
    rows = audit_scd2.read_rows(
        [
            HEADER,
            "E1,2026-01-01,2026-01-20,false,Data,50",
            "E1,2026-01-05,2026-01-06,false,Data,60",
            "E1,2026-01-10,2026-01-12,false,Data,70",
            f"E1,2026-01-21,{OPEN},true,Data,80",
        ],
        rules,
    )
    results = {item.name: item for item in audit_scd2.audit(rows, rules)}
    assert results["no_overlaps"].details["count"] == 2
    assert results["contiguous_history"].status == "PASS"


def test_single_day_version_is_valid_only_when_closed() -> None:
    lines = ("E1,2026-01-01,2026-01-01,false,Data,50", f"E1,2026-01-02,{OPEN},true,Data,60")
    assert _hits(_statuses(*lines)) == set()
    assert _statuses(*lines, interval="half-open")["no_negative_ranges"] == "FAIL"


def test_negative_range_fails() -> None:
    statuses = _statuses(
        "E1,2026-01-05,2026-01-01,false,Data,50", f"E1,2026-01-06,{OPEN},true,Data,60"
    )
    assert _hits(statuses) == {"no_negative_ranges"}


def test_duplicate_version_key_fails() -> None:
    statuses = _statuses(f"E1,2026-01-01,{OPEN},true,Data,50", f"E1,2026-01-01,{OPEN},true,Data,60")
    assert statuses["unique_version_key"] == "FAIL"


def test_missing_current_row_fails() -> None:
    statuses = _statuses("E1,2026-01-01,2026-01-04,false,Data,50")
    assert _hits(statuses) == {"single_current"}


def test_current_flag_on_the_wrong_version_fails() -> None:
    statuses = _statuses(
        "E1,2026-01-01,2026-01-04,true,Data,50", f"E1,2026-01-05,{OPEN},false,Data,60"
    )
    assert _hits(statuses) == {"current_matches_open_end"}


def test_unchanged_neighbours_warn_but_a_revert_does_not() -> None:
    unchanged = _statuses(
        "E1,2026-01-01,2026-01-04,false,Data,50", f"E1,2026-01-05,{OPEN},true,Data,50"
    )
    assert _hits(unchanged) == {"unchanged_versions_collapsed"}

    revert = _statuses(
        "E1,2026-01-01,2026-01-04,false,Data,50",
        "E1,2026-01-05,2026-01-08,false,Sales,50",
        f"E1,2026-01-09,{OPEN},true,Data,50",
    )
    assert _hits(revert) == set()


def test_missing_tracked_column_is_skipped_not_passed() -> None:
    statuses = _statuses(f"E1,2026-01-01,{OPEN},true,Data,50", tracked=("department", "role"))
    assert statuses["unchanged_versions_collapsed"] == "SKIP"


def test_null_open_end_must_be_declared() -> None:
    line = "E1,2026-01-01,,true,Data,50"
    assert _statuses(line)["parseable_rows"] == "FAIL"
    assert _hits(_statuses(line, open_end=None)) == set()


@pytest.mark.parametrize(
    "line",
    [
        f",2026-01-01,{OPEN},true,Data,50",
        f"E1,05.01.2026,{OPEN},true,Data,50",
        f"E1,2026-01-01 13:30:00,{OPEN},true,Data,50",
        f"E1,2026-01-01,{OPEN},maybe,Data,50",
    ],
)
def test_unparseable_rows_fail(line: str) -> None:
    assert _statuses(line)["parseable_rows"] == "FAIL"


@pytest.mark.parametrize(
    "line",
    [
        f"E1,2026-01-01,{OPEN},true,Data",  # a column is missing
        f"E1,2026-01-01,{OPEN},true,Data,50,extra",
    ],
)
def test_rows_with_the_wrong_number_of_columns_fail(line: str) -> None:
    rules = audit_scd2.Convention(tracked=TRACKED)
    rows = audit_scd2.read_rows([HEADER, f"E0,2026-01-01,{OPEN},true,Data,50", line], rules)
    result = audit_scd2.audit(rows, rules, expect_keys=2)
    by_name = {item.name: item for item in result}
    assert by_name["parseable_rows"].status == "FAIL"
    assert by_name["parseable_rows"].details["examples"] == [
        "line 3 (emp_id=E1): wrong number of columns"
    ]
    assert by_name["key_count"].status == "PASS"  # the bad row is not also a lost employee


def test_gap_fails_unless_allowed(tmp_path: Path) -> None:
    export = tmp_path / "scd2.csv"
    export.write_text(
        f"{HEADER}\nE1,2026-01-01,2026-01-03,false,Data,50\nE1,2026-01-06,{OPEN},true,Data,60\n",
        encoding="utf-8",
    )
    assert audit_scd2.main(["--csv", str(export)]) == 1
    assert audit_scd2.main(["--csv", str(export), "--allow-gaps"]) == 0


def test_midnight_timestamps_from_export_tools_are_accepted() -> None:
    statuses = _statuses(f"E1,2026-01-01 00:00:00,{OPEN}T00:00:00.000,True,Data,50")
    assert _hits(statuses) == set()


def test_cli_reads_stdin_with_bom_and_checks_counts(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    content = f"﻿{HEADER}\r\nE1,2026-01-01,{OPEN},True,Data,50\r\n".encode()

    def run(*args: str) -> int:
        monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(content)))
        return audit_scd2.main(["--json", *args])

    assert run("--expect-versions", "1", "--expect-keys", "1") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["interval"] == "closed"
    assert payload["open_end"] == OPEN
    assert run("--expect-versions", "2") == 1


def test_cli_never_prints_tracked_values(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    export = tmp_path / "scd2.csv"
    export.write_text(
        f"{HEADER}\nE1,2026-01-01,2026-01-09,false,SentinelDept,987.65\n"
        f"E1,2026-01-05,{OPEN},true,SentinelDept,987.65\n",
        encoding="utf-8",
    )
    tracked = ["--tracked", ",".join(TRACKED)]
    assert audit_scd2.main(["--csv", str(export), *tracked]) == 1
    assert audit_scd2.main(["--csv", str(export), *tracked, "--json"]) == 1
    output = capsys.readouterr().out
    assert "E1" in output
    assert "SentinelDept" not in output
    assert "987.65" not in output


@pytest.mark.parametrize("content", ["", f"{HEADER}\n", "emp_id,valid_from\nE1,2026-01-01\n"])
def test_cli_rejects_input_it_cannot_audit(
    content: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    export = tmp_path / "scd2.csv"
    export.write_text(content, encoding="utf-8")
    assert audit_scd2.main(["--csv", str(export)]) == 2
    assert "Cannot audit the export" in capsys.readouterr().err


# What DuckDB printed on stdout before the CSV for a 25-second query in the reporting container.
PROGRESS_BAR = "\r100% \u2595" + "\u2588" * 60 + "\u258f (00:00:25.52 elapsed)     \n"


def test_cli_skips_a_progress_bar_before_the_header(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    export = tmp_path / "scd2.csv"
    export.write_bytes((PROGRESS_BAR + f"{HEADER}\nE1,2026-01-01,{OPEN},true,Data,50\n").encode())
    assert audit_scd2.main(["--csv", str(export)]) == 0
    assert "Skipped 2 line(s) printed before the CSV header" in capsys.readouterr().err


def test_without_a_header_line_the_usual_error_stays(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    export = tmp_path / "scd2.csv"
    export.write_bytes((PROGRESS_BAR + "emp_id,valid_from\nE1,2026-01-01\n").encode())
    assert audit_scd2.main(["--csv", str(export)]) == 2
    assert "missing" in capsys.readouterr().err
