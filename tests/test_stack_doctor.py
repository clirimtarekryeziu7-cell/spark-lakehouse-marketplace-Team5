"""Unit tests for `plugins/lakehouse-dev-ops/skills/stack-doctor/scripts/check_stack.py`."""

from __future__ import annotations

import importlib.util
import json
from dataclasses import asdict
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
CHECK_STACK_PATH = (
    REPO_ROOT
    / "plugins"
    / "lakehouse-dev-ops"
    / "skills"
    / "stack-doctor"
    / "scripts"
    / "check_stack.py"
)


def _load_check_stack() -> Any:
    spec = importlib.util.spec_from_file_location("check_stack", CHECK_STACK_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    import sys

    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _create_starter_skeleton(root: Path, check_stack: Any, *, populate_data: bool = True) -> None:
    for rel in check_stack.EXPECTED_PROJECT_FILES:
        file_path = root / rel
        file_path.parent.mkdir(parents=True, exist_ok=True)
        file_path.write_text("# stub\n", encoding="utf-8")

    if populate_data:
        for dataset in check_stack.REQUIRED_DATASETS:
            ds_dir = root / "data" / "landing" / dataset
            ds_dir.mkdir(parents=True, exist_ok=True)
            (ds_dir / "sample.txt").write_text("ok\n", encoding="utf-8")


def test_parse_env_keys_handles_comments_quotes_and_exports(tmp_path: Path) -> None:
    check_stack = _load_check_stack()
    env_file = tmp_path / ".env"
    env_file.write_text(
        "\ufeff# Comment line\n"
        "export R2_ACCOUNT_ID='placeholder-acct'\n"
        'R2_BUCKET_NAME="placeholder-bucket"\n'
        "R2_PREFIX=course-2026\n"
        "R2_STUDENT_ACCESS_KEY_ID=\n",
        encoding="utf-8",
    )

    parsed = check_stack.parse_env_keys(env_file)
    assert parsed["R2_ACCOUNT_ID"] is True
    assert parsed["R2_BUCKET_NAME"] is True
    assert parsed["R2_PREFIX"] is True
    assert parsed["R2_STUDENT_ACCESS_KEY_ID"] is False


def test_check_env_config_never_exposes_values(tmp_path: Path, capsys: Any) -> None:
    check_stack = _load_check_stack()
    _create_starter_skeleton(tmp_path, check_stack, populate_data=True)

    sentinel_alpha = "placeholder-alpha-value"
    sentinel_beta = "dummy-value-beta-for-test-only"
    (tmp_path / ".env").write_text(
        f"R2_ACCOUNT_ID={sentinel_alpha}\n"
        "R2_BUCKET_NAME=sample-bucket-name\n"
        "R2_PREFIX=course-2026\n"
        "R2_STUDENT_ACCESS_KEY_ID=sample-access-label\n"
        f"R2_STUDENT_SECRET_ACCESS_KEY={sentinel_beta}\n",
        encoding="utf-8",
    )

    env_result = check_stack.check_env_config(tmp_path)
    assert env_result.status == "PASS"
    serialized = json.dumps(asdict(env_result))
    assert sentinel_alpha not in serialized
    assert sentinel_beta not in serialized

    exit_code = check_stack.main(["--project-root", str(tmp_path), "--skip-docker", "--json"])
    assert exit_code == 0
    captured = capsys.readouterr().out
    assert sentinel_alpha not in captured
    assert sentinel_beta not in captured
    parsed_json = json.loads(captured)
    assert parsed_json["results"][1]["details"]["r2_keys"]["R2_ACCOUNT_ID"] == "SET"


def test_check_landing_data_complete_vs_incomplete(tmp_path: Path) -> None:
    check_stack = _load_check_stack()
    _create_starter_skeleton(tmp_path, check_stack, populate_data=True)
    assert check_stack.check_landing_data(tmp_path).status == "PASS"

    # Empty one dataset folder
    empty_target = tmp_path / "data" / "landing" / "fx_rates" / "sample.txt"
    empty_target.unlink()
    incomplete = check_stack.check_landing_data(tmp_path)
    assert incomplete.status == "FAIL"
    assert "fx_rates" in incomplete.details["empty_datasets"]


def test_cli_returns_nonzero_when_prereqs_missing(tmp_path: Path, capsys: Any) -> None:
    check_stack = _load_check_stack()
    exit_code = check_stack.main(["--project-root", str(tmp_path), "--skip-docker", "--json"])
    assert exit_code == 1
    payload = json.loads(capsys.readouterr().out)
    statuses = {item["name"]: item["status"] for item in payload["results"]}
    assert statuses["project_structure"] == "FAIL"
    assert statuses["env_config"] == "FAIL"
    assert statuses["landing_data"] == "FAIL"
    assert statuses["docker_compose"] == "SKIP"
