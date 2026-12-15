"""Unit tests for `plugins/lakehouse-reporting-ml/skills/leakage-audit/scripts/audit_leakage.py`."""

from __future__ import annotations

import csv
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
    / "lakehouse-reporting-ml"
    / "skills"
    / "leakage-audit"
    / "scripts"
    / "audit_leakage.py"
)


def _load_audit() -> Any:
    spec = importlib.util.spec_from_file_location("audit_leakage", AUDIT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


audit_leakage = _load_audit()


def _row(number: int, **changes: str) -> dict[str, str]:
    """One valid, fully observed wave 1 row. Every fourth employee leaves."""
    row = {
        "emp_id": f"E{number:03}",
        "snapshot_wave": "1",
        "cutoff_date": "2026-01-17",
        "as_of_date": "2026-01-16",
        "department": "Data",
        "seniority_level": "Mid",
        "compa_ratio": str(0.9 + number % 5 * 0.05),
        "tenure_years": str(1 + number % 7),
        "days_worked": str(8 + number % 3),
        "total_hours": str(60 + number % 3),
        "weekend_days_worked": str(number % 3),
        "enps_score": str(number % 11),
        "churned_within_quarter": "1" if number % 4 == 0 else "0",
        "churn_type": "voluntary" if number % 4 == 0 else "",
        "label_horizon_end": "2026-04-16",
        "label_observed": "True",
        "_gold_updated_at": "2026-05-01 10:00:00",
    }
    return {**row, **changes}


def _table(**changes: str) -> list[dict[str, str]]:
    return [_row(number, **changes) for number in range(60)]


def _csv(rows: list[dict[str, str]]) -> str:
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=list(rows[0]))
    writer.writeheader()
    writer.writerows(rows)
    return buffer.getvalue()


def _run(rows: list[dict[str, str]], **options: Any) -> dict[str, Any]:
    return {item.name: item for item in audit_leakage.audit(rows, **options)}


def _hits(results: dict[str, Any]) -> dict[str, str]:
    return {name: r.status for name, r in results.items() if r.status in ("WARN", "FAIL")}


def test_clean_snapshot_passes_every_check() -> None:
    results = _run(_table(), features=["compa_ratio", "enps_score"], baseline=_table())
    assert {item.status for item in results.values()} == {"PASS"}
    assert len(results) == 14


@pytest.mark.parametrize(
    ("changes", "check"),
    [
        ({"as_of_date": "2026-01-17"}, "cutoff_is_consistent"),
        ({"cutoff_date": ""}, "cutoff_is_consistent"),
        ({"label_horizon_end": "2026-04-17"}, "label_window_is_future"),
        ({"churned_within_quarter": "0", "label_observed": "False"}, "unobserved_is_not_stayed"),
        ({"churned_within_quarter": ""}, "unobserved_is_not_stayed"),
        ({"days_worked": "17"}, "features_fit_the_window"),
        ({"weekend_days_worked": "5"}, "features_fit_the_window"),
        ({"total_hours": "900"}, "features_fit_the_window"),
        ({"tenure_years": "-0.1"}, "features_fit_the_window"),
        ({"emp_id": "E002"}, "unique_snapshot_key"),
        ({"emp_id": ""}, "parseable_rows"),
        ({"churned_within_quarter": "2"}, "parseable_rows"),
        ({"as_of_date": "soon"}, "parseable_rows"),
    ],
)
def test_one_bad_row_fails_the_right_check(changes: dict[str, str], check: str) -> None:
    rows = _table()
    rows[1] = _row(1, **changes)
    assert _hits(_run(rows))[check] == "FAIL"


def test_the_last_possible_values_still_fit_the_window() -> None:
    rows = _table()
    rows[1] = _row(1, days_worked="16", weekend_days_worked="4", tenure_years="0")
    assert _hits(_run(rows)) == {}


def test_a_second_cutoff_in_one_snapshot_fails() -> None:
    rows = _table()
    rows[1] = _row(
        1, cutoff_date="2026-01-16", as_of_date="2026-01-15", label_horizon_end="2026-04-15"
    )
    assert _hits(_run(rows)) == {"cutoff_is_consistent": "FAIL"}


def test_an_early_departure_is_a_valid_label_before_the_window_is_over() -> None:
    rows = [
        {**row, "label_observed": "False", "churned_within_quarter": label}
        for row, label in zip(_table(), ["1", ""] * 30, strict=True)
    ]
    results = _run(rows)
    assert _hits(results) == {}
    assert "30 left, 0 stayed, 30 not known yet" in results["unobserved_is_not_stayed"].summary
    assert results["no_label_proxy"].status == "SKIP"


def test_compa_ratio_from_other_peers_is_a_warning() -> None:
    rows = [{**row, "compa_ratio": str(float(row["compa_ratio"]) * 1.03)} for row in _table()]
    assert _hits(_run(rows)) == {"peer_median_is_point_in_time": "WARN"}


def test_column_that_gives_the_label_away_is_a_warning() -> None:
    rows = [{**row, "days_off": str(int(row["churned_within_quarter"]) * 5)} for row in _table()]
    result = _run(rows)["no_label_proxy"]
    assert (result.status, result.details["examples"]) == ("WARN", ["days_off: 1.00"])


def test_nulls_that_give_the_label_away_are_a_warning() -> None:
    rows = [
        {**row, "manager_id": "" if row["churned_within_quarter"] == "1" else "M1"}
        for row in _table()
    ]
    result = _run(rows)["no_label_proxy"]
    assert (result.status, result.details["examples"]) == ("WARN", ["manager_id being NULL: 1.00"])


def test_separation_matches_known_auc_values() -> None:
    assert audit_leakage.separation([1, 2, 3, 4], [0, 0, 1, 1]) == 1.0
    assert audit_leakage.separation([4, 3, 2, 1], [0, 0, 1, 1]) == 1.0
    assert audit_leakage.separation([1, 1, 1, 1], [0, 0, 1, 1]) == 0.5
    assert audit_leakage.separation([1, 2, 3, 4], [0, 1, 0, 1]) == 0.75


def test_model_inputs_from_the_outcome_fail() -> None:
    features = ["compa_ratio", "churn_type_voluntary", "termination_date", "department_Data"]
    results = _run(_table(), features=features)
    assert _hits(results) == {"forbidden_features": "FAIL"}
    assert results["forbidden_features"].details["examples"] == features[1:3]


def test_ids_and_unknown_model_inputs_are_warnings() -> None:
    results = _run(_table(), features=["emp_id", "sick_days", "enps_score"])
    assert _hits(results) == {"features_are_traceable": "WARN"}
    assert results["features_are_traceable"].details["count"] == 2


def test_model_inputs_are_skipped_without_a_list() -> None:
    assert _run(_table())["forbidden_features"].status == "SKIP"


def test_missing_optional_columns_are_skipped_not_passed() -> None:
    keep = ("emp_id", "snapshot_wave", "churned_within_quarter")
    results = _run([{name: row[name] for name in keep} for row in _table()])
    skipped = {name for name, item in results.items() if item.status == "SKIP"}
    assert skipped >= {
        "cutoff_is_consistent",
        "label_window_is_future",
        "unobserved_is_not_stayed",
        "features_fit_the_window",
        "peer_median_is_point_in_time",
    }


# ---------- --baseline ----------


def test_only_labels_and_technical_columns_may_change() -> None:
    before = _table(
        churned_within_quarter="",
        churn_type="",
        label_observed="False",
        _gold_updated_at="2026-01-17 10:00:00",
        snapshot_wave="1.0",
    )
    assert _hits(_run(_table(), baseline=before)) == {}


def test_a_changed_feature_fails() -> None:
    before = _table()
    before[3] = _row(3, enps_score="")
    results = _run(_table(), baseline=before)
    assert _hits(results) == {"features_are_frozen": "FAIL"}
    assert results["features_are_frozen"].details["examples"] == [
        "enps_score: 1 employee(s), e.g. E003 / wave 1"
    ]


def test_number_formatting_is_not_a_change() -> None:
    before = [{**row, "days_worked": f"{row['days_worked']}.0"} for row in _table()]
    assert _hits(_run(_table(), baseline=before)) == {}


def test_a_changed_population_fails() -> None:
    results = _run(_table()[1:], baseline=_table()[:-1])
    assert _hits(results)["population_is_frozen"] == "FAIL"
    assert results["population_is_frozen"].details["examples"] == [
        "E000 / wave 1: gone",
        "E059 / wave 1: new",
    ]


def test_a_changed_known_label_is_a_warning() -> None:
    before = _table()
    before[1] = _row(1, churned_within_quarter="1")
    assert _hits(_run(_table(), baseline=before)) == {"labels_only_get_filled": "WARN"}


def test_baseline_from_before_the_wave_ended_is_not_compared() -> None:
    before = _table(cutoff_date="2026-01-15", as_of_date="2026-01-14", days_worked="1")
    results = _run(_table(), baseline=before)
    assert _hits(results) == {"same_cutoff": "FAIL"}
    assert results["features_are_frozen"].status == "SKIP"


def test_baseline_of_another_snapshot_is_skipped() -> None:
    results = _run(_table(), baseline=_table(snapshot_wave="2"))
    assert results["features_are_frozen"].status == "SKIP"


# ---------- later snapshots and the out-of-time test ----------


def _later(cutoff: str, as_of: str, horizon_end: str, **changes: str) -> list[dict[str, str]]:
    """A test snapshot of the evaluation table: keyed by cut-off date, all from wave 2."""
    dates = {"cutoff_date": cutoff, "as_of_date": as_of, "label_horizon_end": horizon_end}
    return _table(snapshot_wave="2", **dates, **changes)


APRIL = ("2026-04-21", "2026-04-20", "2026-07-19")  # starts after the wave 1 labels end
HOLDOUT = ("2026-07-20", "2026-07-19", "2026-09-27")  # 70 days


def test_snapshots_of_one_wave_with_several_cutoffs_need_the_cutoff_column() -> None:
    rows = _later(*APRIL) + _later(*HOLDOUT)
    by_wave = _run(rows, horizon_days=70)
    assert by_wave["unique_snapshot_key"].status == "FAIL"
    assert by_wave["cutoff_is_consistent"].status == "FAIL"

    by_cutoff = _run(rows, snapshot="cutoff_date")
    assert by_cutoff["unique_snapshot_key"].status == "PASS"
    assert by_cutoff["cutoff_is_consistent"].status == "PASS"
    assert "cut-off 2026-07-20" in by_cutoff["cutoff_is_consistent"].summary
    # One --horizon-days for both: the 70-day holdout must be audited on its own.
    assert by_cutoff["label_window_is_future"].status == "FAIL"


def test_a_fair_later_test_passes() -> None:
    results = _run(_table(), test=_later(*APRIL), features=["compa_ratio", "enps_score"])
    assert _hits(results) == {}
    assert "after the last training label (2026-04-16)" in (
        results["test_after_training_labels"].summary
    )


def test_a_test_cut_before_the_training_labels_end_fails() -> None:
    wave_2 = _later("2026-02-28", "2026-02-27", "2026-05-28")
    results = _run(_table(), test=wave_2)
    assert results["test_after_training_labels"].status == "FAIL"
    assert results["test_after_training_labels"].details["examples"] == [
        "test cut-off 2026-02-28 is not after 2026-04-16"
    ]


def test_a_shorter_test_label_window_is_a_warning() -> None:
    results = _run(_table(), test=_later(*HOLDOUT))
    assert _hits(results) == {"same_label_window": "WARN"}
    assert results["same_label_window"].details["examples"] == ["training 90 days, test 70 days"]


def test_a_model_input_missing_from_the_test_fails() -> None:
    test = [{k: v for k, v in row.items() if k != "compa_ratio"} for row in _later(*APRIL)]
    results = _run(_table(), test=test, features=["compa_ratio", "enps_score"])
    assert results["test_has_model_inputs"].details["examples"] == ["compa_ratio"]


def test_counts_that_grow_with_the_history_are_a_warning() -> None:
    features = ["days_worked", "total_hours", "enps_score"]
    results = _run(_table(), test=_later(*APRIL), features=features)
    assert results["features_comparable_over_time"].status == "WARN"
    assert results["features_comparable_over_time"].details["count"] == 2
    same_day = _run(_table(), test=_table(snapshot_wave="2"), features=features)
    assert same_day["features_comparable_over_time"].status == "SKIP"


def test_test_checks_on_model_inputs_are_skipped_without_a_list() -> None:
    results = _run(_table(), test=_later(*APRIL))
    assert results["test_has_model_inputs"].status == "SKIP"
    assert results["features_comparable_over_time"].status == "SKIP"


# ---------- command line ----------


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig", "utf-16"])
def test_cli_reads_powershell_encodings(tmp_path: Path, capsys: Any, encoding: str) -> None:
    export = tmp_path / "churn.csv"
    export.write_bytes(_csv(_table()).encode(encoding))
    assert audit_leakage.main(["--csv", str(export), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["rows"] == 60


def test_cli_reads_stdin_and_exits_1_on_fail(monkeypatch: Any, capsys: Any) -> None:
    rows = _table()
    rows[1] = _row(1, days_worked="777")
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(_csv(rows).encode())))
    assert audit_leakage.main([]) == 1
    output = capsys.readouterr().out
    assert "[FAIL] features_fit_the_window" in output
    assert "777" not in output  # feature values of employees are never printed


@pytest.mark.parametrize(
    "content", ["", "emp_id,snapshot_wave,churned_within_quarter\n", "a,b\n1,2\n"]
)
def test_cli_exits_2_when_there_is_nothing_to_audit(
    tmp_path: Path, capsys: Any, content: str
) -> None:
    good, bad = tmp_path / "good.csv", tmp_path / "bad.csv"
    good.write_bytes(_csv(_table()).encode())
    bad.write_bytes(content.encode())
    assert audit_leakage.main(["--csv", str(bad)]) == 2
    assert audit_leakage.main(["--csv", str(good), "--baseline", str(bad)]) == 2
    assert "Cannot audit the baseline" in capsys.readouterr().err


def test_rows_with_missing_or_extra_cells_are_reported() -> None:
    lines = _csv(_table()).splitlines()
    lines[1] += ",extra"
    lines[2] = "E001,1"
    results = _run(audit_leakage.read_rows(lines))
    assert results["parseable_rows"].details["count"] == 2


@pytest.mark.parametrize("option", [["--horizon-days", "0"], ["--max-auc", "0.5"]])
def test_cli_refuses_meaningless_limits(option: list[str]) -> None:
    with pytest.raises(SystemExit) as error:
        audit_leakage.main(option)
    assert error.value.code == 2


def test_cli_compares_a_test_export_keyed_by_cutoff(tmp_path: Path, capsys: Any) -> None:
    train, test = tmp_path / "train.csv", tmp_path / "test.csv"
    train.write_bytes(_csv(_table()).encode())
    test.write_bytes(_csv(_later(*APRIL) + _later(*HOLDOUT)).encode("utf-16"))
    assert audit_leakage.main(["--csv", str(train), "--test", str(test)]) == 0
    assert "[WARN] same_label_window" in capsys.readouterr().out
    assert audit_leakage.main(["--csv", str(test), "--snapshot-column", "cutoff_date"]) == 1
    capsys.readouterr()
    test.write_bytes(b"")
    assert audit_leakage.main(["--csv", str(train), "--test", str(test)]) == 2
    assert "Cannot audit the test export" in capsys.readouterr().err


def test_a_duplicate_in_the_baseline_is_a_key_problem() -> None:
    baseline = [*_table(), _row(0, total_hours="99")]
    results = _run(_table(), baseline=baseline)
    assert results["unique_snapshot_key"].details["examples"] == ["baseline E000 / wave 1: 2 rows"]


def test_cli_says_how_many_examples_it_left_out(tmp_path: Path, capsys: Any) -> None:
    export = tmp_path / "churn.csv"
    export.write_bytes(_csv(_table(days_worked="777")).encode())
    assert audit_leakage.main(["--csv", str(export)]) == 1
    assert "- ... and 55 more" in capsys.readouterr().out


# What DuckDB printed on stdout before the CSV for a 25-second query in the reporting container.
PROGRESS_BAR = "\r100% \u2595" + "\u2588" * 60 + "\u258f (00:00:25.52 elapsed)     \n"


def test_cli_skips_a_progress_bar_before_the_header(tmp_path: Path, capsys: Any) -> None:
    export, test = tmp_path / "churn.csv", tmp_path / "test.csv"
    export.write_bytes((PROGRESS_BAR + _csv(_table())).encode())
    test.write_bytes((PROGRESS_BAR + _csv(_later(*APRIL))).encode())
    assert audit_leakage.main(["--csv", str(export), "--test", str(test)]) == 0
    captured = capsys.readouterr()
    assert captured.err.count("Skipped 2 line(s) printed before the CSV header") == 2
    assert "Leakage Audit Report (60 rows)" in captured.out
