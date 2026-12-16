"""Tests for the spark-skew-inspector script; a fake History Server stands in for Spark."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

SCRIPT = (
    Path(__file__).resolve().parents[1]
    / "plugins/spark-medallion-coach/skills/spark-skew-inspector/scripts/summarize_skew.py"
)
spec = importlib.util.spec_from_file_location("summarize_skew", SCRIPT)
skew = importlib.util.module_from_spec(spec)
spec.loader.exec_module(skew)


def stage(stage_id, seconds, input_records=0, shuffled=0, status="COMPLETE", spill=0):
    return {
        "stageId": stage_id,
        "attemptId": 0,
        "status": status,
        "numTasks": 8,
        "inputRecords": input_records,
        "shuffleReadRecords": shuffled,
        "submissionTime": "2026-01-01T10:00:00.000GMT",
        "completionTime": f"2026-01-01T10:00:{seconds:06.3f}GMT",
        "memoryBytesSpilled": spill,
        "diskBytesSpilled": 0,
    }


def summary(records, read_bytes=(0, 0, 0, 0), write_bytes=(0, 0, 0, 0)):
    return {
        "executorRunTime": [10.0, 20.0, 30.0, 40.0],
        "inputMetrics": {"recordsRead": records},
        "shuffleReadMetrics": {"readRecords": records, "readBytes": list(read_bytes)},
        "shuffleWriteMetrics": {"writeBytes": list(write_bytes)},
    }


# A shuffle join: stage 2 scans and writes the shuffle, stage 3 joins and is skewed.
BEFORE = {
    "stages": [
        stage(1, 0.1, input_records=50),
        stage(2, 1.5, input_records=1000),
        stage(3, 0.5, shuffled=1010, spill=2048),
        stage(4, 9.0, input_records=1000, status="SKIPPED"),
    ],
    "tasks": {
        2: summary([100, 120, 130, 140], write_bytes=(1, 2, 3, 5 * 2**20)),
        3: summary([80, 100, 110, 780], read_bytes=(1, 2**20, 2**21, 3 * 2**20)),
    },
    "conf": [["spark.sql.adaptive.enabled", "false"], ["spark.password", "hunter2"]],
}
AFTER = {
    "stages": [stage(5, 1.1, input_records=1000)],
    "tasks": {5: summary([10, 100, 101, 103])},
    "conf": [],
}


def fake(**apps):
    def fetch(path):
        if path.startswith("/applications?"):
            attempt = {"completed": True, "startTime": "2026-01-01T10:00:00.000GMT"}
            return [{"id": name, "name": "bench", "attempts": [attempt]} for name in apps]
        app_id, rest = path.removeprefix("/applications/").split("/", 1)
        if app_id not in apps:
            raise skew.SkewError("History Server answered 404")
        app = apps[app_id]
        if rest == "stages":
            return app["stages"]
        if rest == "environment":
            return {"sparkProperties": app["conf"]}
        return app["tasks"][int(rest.split("/")[1])]

    return fetch


def test_durations_add_the_scan_stage_and_tasks_come_from_the_join_stage() -> None:
    run = skew.summarize(fake(a=BEFORE), "a")
    assert (run["stages"], run["join_stage"]) == ([2, 3], 3)  # stage 1 small, 4 skipped
    assert run["seconds"] == pytest.approx(2.0)
    assert run["records"]["max"] == 780 and run["records_source"] == "shuffle read"
    assert skew.ratio(run["records"]) == pytest.approx(7.8)
    assert run["shuffle_write_max"] == 5 * 2**20  # written by the scan stage
    assert run["spill_memory"] == 2048


def test_before_and_after_table(capsys: pytest.CaptureFixture[str]) -> None:
    assert skew.main(["a", "b"], fetch=fake(a=BEFORE, b=AFTER)) == 0
    out = capsys.readouterr().out
    assert "| Measured stages | 2, 3 | 5 |" in out
    assert "| Records per task, max vs. median | **7.8x** | **1.03x** |" in out
    assert "| Shuffle read per task: median / max | 1.0 MiB / 3.0 MiB | 0 / 0 |" in out
    assert "Before: SKEWED" in out and "After: balanced" in out
    assert "WARNING" not in out
    assert "hunter2" not in out  # only the two named settings are printed


def test_different_input_is_flagged(capsys: pytest.CaptureFixture[str]) -> None:
    half = {**AFTER, "stages": [stage(5, 1.1, input_records=500)]}
    skew.main(["a", "b"], fetch=fake(a=BEFORE, b=half))
    assert "WARNING: the runs read different input (1,000 vs 500" in capsys.readouterr().out


def test_a_single_task_stage_is_not_judged(capsys: pytest.CaptureFixture[str]) -> None:
    write = {**stage(9, 0.2, input_records=1000), "numTasks": 1}
    tasks = {**AFTER["tasks"], 9: AFTER["tasks"][5]}
    app = {**AFTER, "stages": [*AFTER["stages"], write], "tasks": tasks}
    assert skew.summarize(fake(a=app), "a")["join_stage"] == 5  # the write is passed over
    skew.main(["a"], fetch=fake(a={**app, "stages": [write]}))
    assert "CANNOT JUDGE (stage 9 has only one task)" in capsys.readouterr().out


def test_stage_can_be_chosen(capsys: pytest.CaptureFixture[str]) -> None:
    assert skew.main(["a", "--baseline-stage", "2", "--json"], fetch=fake(a=BEFORE)) == 0
    run = json.loads(capsys.readouterr().out)["runs"][0]
    assert (run["join_stage"], run["records_source"]) == (2, "input")
    assert skew.main(["a", "--baseline-stage", "4"], fetch=fake(a=BEFORE)) == 2  # skipped


def test_a_chosen_small_stage_counts_in_the_totals() -> None:
    small = stage(1, 0.1, input_records=50, spill=100)
    app = {
        **BEFORE,
        "stages": [small, *BEFORE["stages"][1:]],
        "tasks": {**BEFORE["tasks"], 1: summary([10, 12, 13, 14])},
    }
    run = skew.summarize(fake(a=app), "a", stage_id=1)
    assert (run["stages"], run["join_stage"]) == ([1, 2, 3], 1)
    assert run["seconds"] == pytest.approx(2.1)
    assert run["spill_memory"] == 2148
    assert run["input_records"] == 1000  # still the large stages, to compare the runs' input


def test_list_applications(capsys: pytest.CaptureFixture[str]) -> None:
    assert skew.main(["--list"], fetch=fake(app1=AFTER)) == 0
    assert "app1  2026-01-01T10:00:00  completed  bench" in capsys.readouterr().out


@pytest.mark.parametrize(
    "argv",
    [["missing"], ["--list"], ["empty"]],
    ids=["unknown id", "no applications", "no records"],
)
def test_problems_are_explained(argv: list[str], capsys: pytest.CaptureFixture[str]) -> None:
    apps = {"empty": {**AFTER, "stages": []}} if argv == ["empty"] else {}
    assert skew.main(argv, fetch=fake(**apps)) == 2
    assert capsys.readouterr().err.startswith("ERROR:")


def test_optimized_stage_needs_a_second_application(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as stopped:
        skew.main(["a", "--optimized-stage", "2"], fetch=fake(a=BEFORE))
    assert stopped.value.code == 2
    assert "--optimized-stage needs a second application id" in capsys.readouterr().err
    # With two ids the option is still allowed.
    assert skew.main(["a", "b", "--optimized-stage", "5"], fetch=fake(a=BEFORE, b=AFTER)) == 0


@pytest.mark.parametrize(
    ("stages", "words"),
    [
        ([], "no stages"),
        (
            [stage(1, 5, input_records=100, status="ACTIVE")],
            "No stage of this application is complete",
        ),
        ([stage(1, 5, input_records=100, status="FAILED")], "it may have failed"),
        ([stage(1, 5, input_records=0)], "No completed stage read any records"),
    ],
    ids=["no stages", "none complete", "all failed", "complete but no records"],
)
def test_an_unfinished_application_is_explained(
    stages: list[dict], words: str, capsys: pytest.CaptureFixture[str]
) -> None:
    assert skew.main(["a"], fetch=fake(a={**AFTER, "stages": stages})) == 2
    err = capsys.readouterr().err
    assert words in err
    assert ("event log" in err) == (words != "No completed stage read any records")


@pytest.mark.parametrize("url", ["http://127.0.0.1:1", "file:///etc/passwd"])
def test_unreachable_or_odd_url(url: str, capsys: pytest.CaptureFixture[str]) -> None:
    assert skew.main(["--list", "--url", url]) == 2
    assert "ERROR:" in capsys.readouterr().err
