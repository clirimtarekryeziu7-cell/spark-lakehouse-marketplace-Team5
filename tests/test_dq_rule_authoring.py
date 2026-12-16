"""Unit tests for the dq-rule-authoring skill script (`audit_dq_results.py`)."""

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
    / "dq-and-airflow-ops"
    / "skills"
    / "dq-rule-authoring"
    / "scripts"
    / "audit_dq_results.py"
)
CATALOG = """
| Layer | Other |
| :--- | :--- |
| Silver | `not_a_rule` |

| Layer | Table | Check Name | Severity | Rule |
| :--- | :--- | :--- | :---: | :--- |
| Bronze | all 10 tables | `row_count` | `INFO` | Always passes |
| Silver | `silver_a`, `silver_b` | `not_null_id`, `unique_id` | `ERROR` | Key |
| Silver | `silver_a` | `duplicate_rate` | `WARN` | > 5% |
| Silver | `silver_a` | quarantine routing | – | `bad_row` |
| Gold | `gold_a` | `input_not_empty_<input>` (`orders`, `people`) | `ERROR` | Has rows |
| Gold | `gold_a_wave_<n>` | `unique_id` | `ERROR` | Key |
| Bronze | all with `_bad` (all except `clients`, `orders`) | `corrupt_records` | `WARN` | 0 |
| Gold | `gold_b` | `not_null_id` | `ERROR` | Key |
| Gold | `gold_b_wave_<n>` | same checks as `gold_b` | – | Later waves |
"""


def _load_audit() -> Any:
    spec = importlib.util.spec_from_file_location("audit_dq_results", AUDIT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


dq = _load_audit()


def _row(check: str = "not_null_id", **overrides: Any) -> dict[str, str]:
    row = {
        "run_id": "run-1",
        "batch_date": "2026-01-01",
        "layer": "silver",
        "table_name": "silver_a",
        "check_name": check,
        "severity": "ERROR",
        "status": "PASS",
        "failed_count": "0",
        "total_count": "10",
    }
    return row | {key: str(value) for key, value in overrides.items()}


def _hits(*rows: dict[str, str], **options: Any) -> dict[str, str]:
    """Audit `rows` and return `{check name: status}` for everything that is not clean."""
    results = dq.audit(rows, **options)
    return {item.name: item.status for item in results if item.status in ("WARN", "FAIL")}


def _to_csv(rows: list[dict[str, str]]) -> str:
    return "\n".join([",".join(rows[0]), *(",".join(row.values()) for row in rows)]) + "\n"


def test_well_formed_results_have_no_findings() -> None:
    assert (
        _hits(
            _row(),
            _row("unique_id", status="FAIL", failed_count=2),
            _row("duplicate_rate", severity="WARN", status="WARN", failed_count=1),
            _row("quarantine_ratio", severity="WARN", failed_count=1),  # below its threshold
            _row("row_count", severity="INFO"),
            _row(batch_date="2026-01-02", run_id="run-2"),
        )
        == {}
    )


@pytest.mark.parametrize("severity", ["CRITICAL", "error", ""])
def test_unknown_severity_fails(severity: str) -> None:
    assert _hits(_row(severity=severity))["known_severity"] == "FAIL"


@pytest.mark.parametrize(
    ("severity", "status"), [("WARN", "FAIL"), ("ERROR", "WARN"), ("INFO", "WARN"), ("ERROR", "")]
)
def test_status_must_fit_the_severity(severity: str, status: str) -> None:
    hits = _hits(_row(severity=severity, status=status, failed_count=1))
    assert hits == {"status_matches_severity": "FAIL"}


@pytest.mark.parametrize(
    "overrides", [{"status": "FAIL"}, {"failed_count": -1}, {"failed_count": "many"}]
)
def test_counts_must_explain_the_status(overrides: dict[str, Any]) -> None:
    assert _hits(_row(**overrides)) == {"counts_explain_status": "FAIL"}


@pytest.mark.parametrize("name", ["NotNullId", "not-null-id", "not null id", "not_null_", ""])
def test_check_name_must_be_snake_case(name: str) -> None:
    assert _hits(_row(name)) == {"check_names_snake_case": "FAIL"}


def test_two_rules_sharing_a_name_are_found() -> None:
    assert _hits(_row(), _row()) == {"one_row_per_check": "FAIL"}


def test_results_of_two_runs_for_one_table_and_date_are_found() -> None:
    assert _hits(_row(), _row("unique_id", run_id="run-2")) == {
        "one_run_per_table_and_date": "FAIL"
    }


def test_severity_change_between_dates_warns() -> None:
    hits = _hits(_row(), _row(batch_date="2026-01-02", severity="WARN"))
    assert hits == {"stable_severity": "WARN"}


def test_error_rule_that_never_saw_rows_warns() -> None:
    empty = _row(total_count=0)
    assert _hits(empty) == {"hard_rules_saw_rows": "WARN"}
    # An empty batch is fine as long as the rule ran on rows on another date.
    assert _hits(empty, _row(batch_date="2026-01-02")) == {}


def test_required_rule_must_have_a_result() -> None:
    assert _hits(_row(), required=["silver_a.not_null_id"]) == {}
    assert _hits(_row(), required=["silver_a.new_rule"]) == {"required_rules_recorded": "FAIL"}


def test_catalog_skips_other_tables_routing_rows_and_examples() -> None:
    rules = dq.parse_catalog(CATALOG)
    names = {name for rule in rules for name in rule.checks}
    assert names == {
        "row_count",
        "not_null_id",
        "unique_id",
        "duplicate_rate",
        "input_not_empty_<input>",
        "corrupt_records",
    }


def test_complete_documented_results_have_no_findings() -> None:
    rows = [
        _row("row_count", layer="bronze", table_name="orders", severity="INFO"),
        _row(),
        _row("unique_id"),
        _row("duplicate_rate", severity="WARN"),
        _row("input_not_empty_orders", layer="gold", table_name="gold_a"),
        _row("unique_id", layer="gold", table_name="gold_a_wave_2"),
    ]
    assert _hits(*rows, rules=dq.parse_catalog(CATALOG)) == {}


def test_catalog_differences_are_reported() -> None:
    rows = [
        _row(),
        _row("duplicate_rate"),  # documented as WARN
        _row("surprise", severity="WARN"),  # not documented
    ]
    results = {item.name: item for item in dq.audit(rows, rules=dq.parse_catalog(CATALOG))}

    assert results["severity_matches_catalog"].status == "FAIL"
    assert results["severity_matches_catalog"].details["examples"] == [
        "silver_a.duplicate_rate: recorded ERROR, documented WARN"
    ]
    assert results["recorded_rules_documented"].details["examples"] == ["silver: silver_a.surprise"]
    # silver_b has no results at all, so it was not built: only silver_a is reported.
    assert results["documented_rules_recorded"].details["examples"] == [
        "silver: silver_a.unique_id"
    ]


def test_same_table_name_in_another_layer_is_not_documented() -> None:
    hits = _hits(_row(layer="gold"), rules=dq.parse_catalog(CATALOG))
    assert hits["recorded_rules_documented"] == "WARN"


def test_without_a_catalog_those_checks_are_skipped_not_passed() -> None:
    statuses = {item.name: item.status for item in dq.audit([_row()])}
    assert statuses["recorded_rules_documented"] == "SKIP"
    assert statuses["severity_matches_catalog"] == "SKIP"
    assert statuses["documented_rules_recorded"] == "SKIP"


def test_cli_reads_stdin_with_bom_and_returns_exit_codes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    catalog = tmp_path / "architecture.md"
    catalog.write_text(CATALOG, encoding="utf-8")
    content = ("﻿" + _to_csv([_row(), _row("unique_id")])).encode()

    def run(*args: str) -> int:
        monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(content)))
        return dq.main(["--json", "--catalog", str(catalog), *args])

    assert run() == 0
    assert json.loads(capsys.readouterr().out)["rows"] == 2
    assert run("--require", "silver_a.new_rule") == 1


@pytest.mark.parametrize(
    ("content", "catalog"),
    [
        ("", CATALOG),
        (_to_csv([_row()]).splitlines()[0], CATALOG),
        ("run_id,check_name\nr,c\n", CATALOG),
        (_to_csv([_row()]).rstrip() + ",extra\n", CATALOG),
        (_to_csv([_row()]).rstrip().rsplit(",", 1)[0] + "\n", CATALOG),
        (_to_csv([_row()]), "# No rule table here\n"),
    ],
)
def test_cli_rejects_input_it_cannot_audit(
    content: str, catalog: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    export, document = tmp_path / "dq.csv", tmp_path / "architecture.md"
    export.write_text(content, encoding="utf-8")
    document.write_text(catalog, encoding="utf-8")
    assert dq.main(["--csv", str(export), "--catalog", str(document)]) == 2
    assert "Cannot audit the DQ results" in capsys.readouterr().err


def test_severity_check_does_not_depend_on_row_order() -> None:
    rules = dq.parse_catalog(CATALOG)
    old = _row("duplicate_rate", severity="ERROR", batch_date="2026-01-01")
    new = _row("duplicate_rate", severity="WARN", batch_date="2026-01-02")
    for rows in ([old, new], [new, old]):
        results = {item.name: item for item in dq.audit(rows, rules=rules)}
        assert results["severity_matches_catalog"].details["examples"] == [
            "silver_a.duplicate_rate: recorded ERROR, documented WARN"
        ]


def test_all_except_leaves_out_the_named_tables() -> None:
    rules = dq.parse_catalog(CATALOG)

    def documented(table: str) -> bool:
        row = _row("corrupt_records", layer="bronze", table_name=table, severity="WARN")
        return "recorded_rules_documented" not in _hits(row, rules=rules)

    assert documented("invoices")
    assert not documented("clients")
    assert not documented("orders")


def test_a_later_wave_uses_the_rules_of_its_base_table() -> None:
    rules = dq.parse_catalog(CATALOG)
    ok = _row(layer="gold", table_name="gold_b_wave_2")
    assert _hits(ok, rules=rules) == {}
    wrong = _row(layer="gold", table_name="gold_b_wave_2", severity="WARN", status="PASS")
    assert _hits(wrong, rules=rules)["severity_matches_catalog"] == "FAIL"
    other = _row("surprise", layer="gold", table_name="gold_b_wave_2")
    assert _hits(other, rules=rules)["recorded_rules_documented"] == "WARN"


# What DuckDB printed on stdout before the CSV for a 25-second query in the reporting container.
PROGRESS_BAR = "\r100% \u2595" + "\u2588" * 60 + "\u258f (00:00:25.52 elapsed)     \n"


def test_cli_skips_a_progress_bar_before_the_header(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    export = tmp_path / "dq.csv"
    export.write_bytes((PROGRESS_BAR + _to_csv([_row()])).encode())
    assert dq.main(["--csv", str(export)]) == 0
    captured = capsys.readouterr()
    assert "Skipped 2 line(s) printed before the CSV header" in captured.err
    assert "DQ Results Audit (1 rows" in captured.out
