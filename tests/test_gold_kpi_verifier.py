"""Unit tests for the gold-kpi-verifier skill script (`check_gold_kpis.py`)."""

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
    / "lakehouse-reporting-ml"
    / "skills"
    / "gold-kpi-verifier"
    / "scripts"
    / "check_gold_kpis.py"
)


def _load() -> Any:
    spec = importlib.util.spec_from_file_location("check_gold_kpis", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


kpis = _load()


def test_every_check_has_a_rule_and_known_placeholders() -> None:
    for check in kpis.CHECKS:
        assert check.rule
        assert check.severity in {"FAIL", "WARN"}
        for name in check.uses:
            assert name in kpis.SILVER
            assert "{" + name + "}" in check.failed_sql
        assert "{t}" in check.failed_sql


def test_interpret_maps_probe_lines_to_statuses() -> None:
    checks = kpis.CHECKS[:4]
    lines = [
        json.dumps({"table": checks[0].table, "name": checks[0].name, "failed": 0, "total": 9}),
        json.dumps({"table": checks[1].table, "name": checks[1].name, "failed": 2, "total": 9}),
        json.dumps({"table": checks[2].table, "name": checks[2].name, "skip": "not built yet"}),
        "some log line the container printed",
    ]
    statuses = [r.status for r in kpis.interpret(lines, checks)]
    assert statuses == ["PASS", "FAIL", "SKIP", "SKIP"]


def test_reporting_scan_flags_silver_reads(tmp_path: Path) -> None:
    views = tmp_path / "reporting" / "views"
    views.mkdir(parents=True)
    (views / "good.py").write_text('T = "gold/gold_department_finance"\n', encoding="utf-8")
    assert kpis.check_reporting_reads_gold_only(tmp_path).status == "PASS"

    (views / "bad.py").write_text('T = "silver/silver_invoices"\n', encoding="utf-8")
    result = kpis.check_reporting_reads_gold_only(tmp_path)
    assert result.status == "FAIL"
    assert "bad.py:1" in result.detail


def test_cli_fails_cleanly_without_docker(tmp_path: Path, monkeypatch: Any, capsys: Any) -> None:
    monkeypatch.setattr(kpis, "run_probe", lambda *a: ([], "docker not found"))
    assert kpis.main(["--project-root", str(tmp_path)]) == 1
    assert "docker not found" in capsys.readouterr().out


# ---------- the real queries, on small Parquet stand-ins for Delta ----------


@pytest.fixture
def duckdb() -> Any:
    """DuckDB is not a dev dependency here, so these tests skip where it is missing."""
    return pytest.importorskip("duckdb")


def _table(duckdb: Any, root: Path, rel: str, sql: str) -> None:
    path = root / rel
    (path / "_delta_log").mkdir(parents=True)
    duckdb.execute(f"COPY ({sql}) TO '{(path / 'part-0.parquet').as_posix()}' (FORMAT parquet)")


def _lakehouse(duckdb: Any, root: Path, labor_jan: float, hours_jan: float = 16.0) -> None:
    # One project, two months: 16 hours in January, 1 in February.
    _table(
        duckdb,
        root,
        "silver/silver_invoices",
        "SELECT * FROM (VALUES ('P1', 1000.0), ('P1', -200.0), ('P1', 500.0)) "
        "t(project_id, amount_eur)",
    )
    _table(
        duckdb,
        root,
        "silver/silver_timesheets",
        "SELECT * FROM (VALUES ('E1', 'P1', DATE '2026-01-14', 8.0), "
        "('E1', 'P1', DATE '2026-01-15', 8.0), ('E1', 'P1', DATE '2026-02-02', 1.0)) "
        "t(emp_id, project_id, work_date, hours)",
    )
    _table(
        duckdb,
        root,
        "gold/gold_project_profitability",
        "SELECT project_id, year_month, inv AS invoiced_revenue_eur, cn AS credit_notes_eur, "
        "inv + cn AS net_revenue_eur, labor AS labor_cost_eur, "
        "inv + cn - labor AS gross_margin_eur, "
        "CASE WHEN inv + cn <> 0 THEN (inv + cn - labor) / (inv + cn) * 100 END "
        "AS gross_margin_pct, 10000.0 AS budget_eur, labor / 100 AS budget_utilization_pct, "
        "hours AS billable_hours "
        f"FROM (VALUES ('P1', '2026-01', 1000.0, -200.0, {labor_jan}, {hours_jan}), "
        "('P1', '2026-02', 500.0, 0.0, 80.0, 1.0)) "
        "t(project_id, year_month, inv, cn, labor, hours)",
    )


def _run(root: Path, monkeypatch: Any) -> dict[str, str]:
    monkeypatch.setenv("GOLD_KPI_SCAN", "parquet")
    proc = subprocess.run(
        [sys.executable, "-"],
        input=kpis.build_probe(str(root)),
        capture_output=True,
        text=True,
        check=True,
    )
    return {f"{r.table}.{r.name}": r.status for r in kpis.interpret(proc.stdout.splitlines())}


def test_correct_mart_passes_and_other_marts_skip(
    duckdb: Any, tmp_path: Path, monkeypatch: Any
) -> None:
    _lakehouse(duckdb, tmp_path, 8 * 50 + 8 * 80)
    status = _run(tmp_path, monkeypatch)
    profit = {k: v for k, v in status.items() if k.startswith("gold_project_profitability.")}
    assert profit and set(profit.values()) == {"PASS"}
    assert status["gold_hr_enps_analytics.grain_unique"] == "SKIP"


def test_lost_timesheet_hours_are_caught(duckdb: Any, tmp_path: Path, monkeypatch: Any) -> None:
    _lakehouse(duckdb, tmp_path, 8 * 50 + 8 * 80, hours_jan=8.0)  # one January day missing in Gold
    status = _run(tmp_path, monkeypatch)
    assert status["gold_project_profitability.billable_hours_match_silver"] == "FAIL"
    assert status["gold_project_profitability.net_revenue_matches_silver"] == "PASS"


def test_every_mart_has_a_not_empty_check() -> None:
    marts = {c.table for c in kpis.CHECKS}
    with_check = {c.table for c in kpis.CHECKS if c.name == "not_empty"}
    assert with_check == marts


def test_a_query_error_or_null_result_fails() -> None:
    check = kpis.CHECKS[0]
    line = json.dumps({"table": check.table, "name": check.name, "error": "NULL"})
    [result] = kpis.interpret([line], [check])
    assert result.status == "FAIL"


def _empty_department_mart(duckdb: Any, root: Path) -> None:
    _table(
        duckdb,
        root,
        "silver/silver_expenses",
        "SELECT * FROM (VALUES ('X1', 10.0)) t(exp_id, amount_eur)",
    )
    _table(
        duckdb,
        root,
        "gold/gold_department_finance",
        "SELECT * FROM (VALUES ('Data', 'Travel', '2026-01', 10.0, 1)) "
        "t(department, category, year_month, total_expense_eur, expense_count) WHERE false",
    )


def test_empty_mart_fails(duckdb: Any, tmp_path: Path, monkeypatch: Any) -> None:
    _empty_department_mart(duckdb, tmp_path)
    status = _run(tmp_path, monkeypatch)
    assert status["gold_department_finance.not_empty"] == "FAIL"
    assert status["gold_department_finance.expenses_match_silver"] == "FAIL"


def test_missing_kpis_fail(duckdb: Any, tmp_path: Path, monkeypatch: Any) -> None:
    _table(
        duckdb,
        tmp_path,
        "gold/gold_project_profitability",
        "SELECT 'P1' AS project_id, '2026-01' AS year_month, 800.0 AS net_revenue_eur, "
        "NULL::DOUBLE AS gross_margin_pct",
    )
    _table(
        duckdb,
        tmp_path,
        "gold/gold_hr_enps_analytics",
        "SELECT 'Data' AS department, 'Mid' AS seniority_level, 'Remote' AS work_mode, "
        "1 AS survey_wave, 4 AS respondent_count, NULL::DOUBLE AS enps_score",
    )
    status = _run(tmp_path, monkeypatch)
    assert status["gold_project_profitability.gross_margin_pct_filled"] == "FAIL"
    assert status["gold_hr_enps_analytics.enps_filled"] == "FAIL"
    assert status["gold_hr_enps_analytics.not_empty"] == "PASS"


def test_summary_that_disagrees_with_the_monthly_mart_fails(
    duckdb: Any, tmp_path: Path, monkeypatch: Any
) -> None:
    _lakehouse(duckdb, tmp_path, labor_jan=160.0)
    # The monthly rows give P1 net revenue 1,300, 17 hours and 240 labour; P2 has no monthly rows.
    _table(
        duckdb,
        tmp_path,
        "gold/gold_project_profitability_summary",
        "SELECT * FROM (VALUES ('P1', 1300.0, 17.0, 240.0, 10000.0, 2.4), "
        "('P2', 50.0, 0.0, 0.0, 0.0, NULL)) t(project_id, net_revenue_eur, billable_hours, "
        "labor_cost_eur, budget_eur, budget_utilization_pct)",
    )
    status = _run(tmp_path, monkeypatch)
    assert status["gold_project_profitability_summary.summary_matches_monthly"] == "FAIL"
    assert status["gold_project_profitability_summary.summary_budget_utilization_formula"] == "PASS"


def test_client_engagement_counts_and_latency_are_checked(
    duckdb: Any, tmp_path: Path, monkeypatch: Any
) -> None:
    _table(
        duckdb,
        tmp_path,
        "silver/silver_crm_events",
        "SELECT * FROM (VALUES ('e1'), ('e2'), ('e3')) t(event_id)",
    )
    _table(
        duckdb,
        tmp_path,
        "gold/gold_client_engagement",
        "SELECT * FROM (VALUES "
        "('C1', 'Gold', 'api_call', DATE '2026-01-01', 2, 120.0, 200.0, 2, 1, 0), "
        "('C1', 'Gold', 'support_ticket', DATE '2026-01-01', 1, 0.0, NULL, 0, 0, 2)) "
        "t(client_id, client_tier, event_type, event_date, event_count, avg_api_latency_ms, "
        "p95_api_latency_ms, latency_sample_count, rate_limited_count, critical_ticket_count)",
    )
    status = _run(tmp_path, monkeypatch)
    assert status["gold_client_engagement.events_match_silver"] == "PASS"
    assert status["gold_client_engagement.latency_only_for_api_calls"] == "FAIL"  # 0.0, not NULL
    assert status["gold_client_engagement.counts_within_events"] == "FAIL"  # 2 critical of 1


def test_attrition_rate_stored_as_percent_fails(
    duckdb: Any, tmp_path: Path, monkeypatch: Any
) -> None:
    _table(
        duckdb,
        tmp_path,
        "gold/gold_hr_attrition",
        "SELECT * FROM (VALUES ('Data', 'Onsite', 'below_0.90', 2, 18, 3, 0, 16.67, 0.0, 16.67)) "
        "t(department, work_mode, compa_ratio_bucket, survey_wave, headcount, "
        "voluntary_terminations, involuntary_terminations, voluntary_attrition_rate, "
        "involuntary_attrition_rate, total_attrition_rate)",
    )
    status = _run(tmp_path, monkeypatch)
    assert status["gold_hr_attrition.attrition_rate_formula"] == "FAIL"
    assert status["gold_hr_attrition.terminations_within_headcount"] == "PASS"


def test_survey_comments_that_identify_people_fail(
    duckdb: Any, tmp_path: Path, monkeypatch: Any
) -> None:
    _table(
        duckdb,
        tmp_path,
        "gold/gold_survey_comments",
        "SELECT * FROM (VALUES "
        "('c1', 'E0001', 1, true, 'Data', 'Senior', NULL, 'Q01', NULL, 9, 'Great team'), "
        "('c2', 'E0002', 1, false, 'Data', 'Junior', 'Remote', 'Q02', 'Promoter', 4, ' ')) "
        "t(comment_id, emp_id, survey_wave, attributes_suppressed, department, seniority_level, "
        "work_mode, "
        "question_id, enps_category, numeric_score, comment_text)",
    )
    status = _run(tmp_path, monkeypatch)
    for check in (
        "only_documented_columns",
        "visible_groups_of_5",
        "suppressed_rows_hide_attributes",
        "hidden_category_hides_score",
        "comment_text_filled",
    ):
        assert status[f"gold_survey_comments.{check}"] == "FAIL", check
    assert status["gold_survey_comments.grain_unique"] == "PASS"


def test_survey_comments_with_documented_columns_and_groups_of_5_pass(
    duckdb: Any, tmp_path: Path, monkeypatch: Any
) -> None:
    _table(
        duckdb,
        tmp_path,
        "gold/gold_survey_comments",
        "SELECT 'c' || i AS comment_id, 1 AS survey_wave, 'Data' AS department, "
        "'Senior' AS seniority_level, 'Remote' AS work_mode, false AS attributes_suppressed, "
        "'Q02' AS question_id, 'Growth' AS dimension, 7 AS numeric_score, "
        "'Promoter' AS enps_category, 'text ' || i AS comment_text, "
        "TIMESTAMP '2026-12-15 00:00:00' AS _gold_updated_at FROM range(5) t(i)",
    )
    status = _run(tmp_path, monkeypatch)
    assert status["gold_survey_comments.only_documented_columns"] == "PASS"
    assert status["gold_survey_comments.visible_groups_of_5"] == "PASS"
