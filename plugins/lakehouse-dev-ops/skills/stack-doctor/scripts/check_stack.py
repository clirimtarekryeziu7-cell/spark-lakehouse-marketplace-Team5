#!/usr/bin/env python3
"""Diagnostic CLI for verifying a local `spark-lakehouse-starter` environment.

Checks project layout, `.env` variable presence (without ever printing secret
values), landing zone dataset directories, Docker Compose service health, and
optionally the reference `clients` PySpark test suite.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

REQUIRED_DATASETS: tuple[str, ...] = (
    "clients",
    "projects",
    "survey_questions",
    "employees",
    "timesheets",
    "fx_rates",
    "invoices",
    "expenses",
    "crm_events",
    "employee_surveys",
)

REQUIRED_R2_VARS: tuple[str, ...] = (
    "R2_ACCOUNT_ID",
    "R2_BUCKET_NAME",
    "R2_PREFIX",
    "R2_STUDENT_ACCESS_KEY_ID",
    "R2_STUDENT_SECRET_ACCESS_KEY",
)

EXPECTED_SERVICES: tuple[str, ...] = (
    "postgres",
    "spark-master",
    "spark-worker",
    "spark-history",
    "airflow-webserver",
    "airflow-scheduler",
    "reporting",
)

EXPECTED_PROJECT_FILES: tuple[str, ...] = (
    "docker-compose.yml",
    ".env.example",
    "scripts/download_data.py",
    "tests/test_clients_pipeline.py",
)


@dataclass(frozen=True)
class CheckResult:
    """Structured result emitted by an individual diagnostic check."""

    name: str
    status: str  # PASS, WARN, FAIL, SKIP
    summary: str
    details: dict[str, Any] = field(default_factory=dict)


def parse_env_keys(env_path: Path) -> dict[str, bool]:
    """Read `.env` keys and return `{key: is_non_empty}` without storing values."""
    if not env_path.is_file():
        return {}

    keys_present: dict[str, bool] = {}
    for raw_line in env_path.read_text(encoding="utf-8-sig").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export ") :].strip()
        if "=" not in line:
            continue
        key, raw_value = line.split("=", 1)
        key = key.strip()
        if not key:
            continue
        value = raw_value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1].strip()
        keys_present[key] = bool(value)
    return keys_present


def check_project_structure(project_root: Path) -> CheckResult:
    """Verify expected starter repository files exist under `project_root`."""
    missing = [rel for rel in EXPECTED_PROJECT_FILES if not (project_root / rel).is_file()]
    if missing:
        return CheckResult(
            name="project_structure",
            status="FAIL",
            summary=f"Missing {len(missing)} expected starter file(s): {', '.join(missing)}",
            details={"missing": missing},
        )
    return CheckResult(
        name="project_structure",
        status="PASS",
        summary=f"All {len(EXPECTED_PROJECT_FILES)} expected starter files are present.",
        details={"checked": list(EXPECTED_PROJECT_FILES)},
    )


def check_env_config(project_root: Path) -> CheckResult:
    """Verify `.env` exists and report `R2_*` key presence without exposing secrets."""
    env_path = project_root / ".env"
    if not env_path.is_file():
        return CheckResult(
            name="env_config",
            status="FAIL",
            summary=(
                "Missing .env file. Copy .env.example to .env and populate dataset credentials."
            ),
            details={"env_exists": False, "r2_keys": {}, "dataset_download_url": "MISSING"},
        )

    parsed = parse_env_keys(env_path)
    r2_status = {key: ("SET" if parsed.get(key, False) else "MISSING") for key in REQUIRED_R2_VARS}
    url_status = "SET" if parsed.get("DATASET_DOWNLOAD_URL", False) else "MISSING"
    missing_r2 = [key for key, state in r2_status.items() if state == "MISSING"]

    if not missing_r2:
        return CheckResult(
            name="env_config",
            status="PASS",
            summary="All required R2_* keys are populated in .env.",
            details={
                "env_exists": True,
                "r2_keys": r2_status,
                "dataset_download_url": url_status,
            },
        )

    if url_status == "SET":
        return CheckResult(
            name="env_config",
            status="WARN",
            summary=(
                "DATASET_DOWNLOAD_URL is set, while some R2_* keys are missing: "
                f"{', '.join(missing_r2)}."
            ),
            details={
                "env_exists": True,
                "r2_keys": r2_status,
                "dataset_download_url": url_status,
            },
        )

    return CheckResult(
        name="env_config",
        status="FAIL",
        summary=f"Missing values in .env for: {', '.join(missing_r2)}.",
        details={
            "env_exists": True,
            "r2_keys": r2_status,
            "dataset_download_url": url_status,
        },
    )


def check_landing_data(project_root: Path, run_verify_script: bool = False) -> CheckResult:
    """Verify all 10 required `./data/landing` directories exist and are non-empty."""
    landing_root = project_root / "data" / "landing"
    if not landing_root.is_dir():
        return CheckResult(
            name="landing_data",
            status="FAIL",
            summary="Landing directory ./data/landing does not exist yet.",
            details={
                "landing_root": str(landing_root),
                "missing_datasets": list(REQUIRED_DATASETS),
                "empty_datasets": [],
            },
        )

    missing_datasets: list[str] = []
    empty_datasets: list[str] = []
    for dataset in REQUIRED_DATASETS:
        dataset_dir = landing_root / dataset
        if not dataset_dir.is_dir():
            missing_datasets.append(dataset)
            continue
        if not any(dataset_dir.iterdir()):
            empty_datasets.append(dataset)

    if missing_datasets or empty_datasets:
        parts: list[str] = []
        if missing_datasets:
            parts.append(f"missing={','.join(missing_datasets)}")
        if empty_datasets:
            parts.append(f"empty={','.join(empty_datasets)}")
        return CheckResult(
            name="landing_data",
            status="FAIL",
            summary=f"Landing dataset folders incomplete ({'; '.join(parts)}).",
            details={
                "missing_datasets": missing_datasets,
                "empty_datasets": empty_datasets,
            },
        )

    if run_verify_script:
        download_script = project_root / "scripts" / "download_data.py"
        if not download_script.is_file():
            return CheckResult(
                name="landing_data",
                status="FAIL",
                summary="Cannot run --verify-checksums: scripts/download_data.py not found.",
                details={"script": str(download_script)},
            )
        proc = subprocess.run(
            [sys.executable, str(download_script), "--verify-only"],
            cwd=project_root,
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode != 0:
            return CheckResult(
                name="landing_data",
                status="FAIL",
                summary="scripts/download_data.py --verify-only failed.",
                details={
                    "returncode": proc.returncode,
                    "stderr": proc.stderr.strip()[-500:],
                    "stdout": proc.stdout.strip()[-500:],
                },
            )
        return CheckResult(
            name="landing_data",
            status="PASS",
            summary=(
                "All 10 landing datasets present and verified via download_data.py --verify-only."
            ),
            details={"datasets": list(REQUIRED_DATASETS), "checksum_verified": True},
        )

    return CheckResult(
        name="landing_data",
        status="PASS",
        summary=(
            f"All {len(REQUIRED_DATASETS)} landing dataset directories are present and non-empty."
        ),
        details={"datasets": list(REQUIRED_DATASETS), "checksum_verified": False},
    )


def _parse_compose_ps_json(stdout: str) -> dict[str, str]:
    """Parse `docker compose ps --format json` output (NDJSON or JSON array)."""
    services: dict[str, str] = {}
    text = stdout.strip()
    if not text:
        return services

    if text.startswith("["):
        try:
            items = json.loads(text)
        except json.JSONDecodeError:
            return services
        if isinstance(items, list):
            for item in items:
                if isinstance(item, dict) and "Service" in item:
                    services[str(item["Service"])] = str(item.get("State", "unknown"))
        return services

    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            item = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(item, dict) and "Service" in item:
            services[str(item["Service"])] = str(item.get("State", "unknown"))
    return services


def check_docker_compose(project_root: Path) -> list[CheckResult]:
    """Validate `docker-compose.yml` syntax and inspect running service status."""
    try:
        config_proc = subprocess.run(
            ["docker", "compose", "config", "--quiet"],
            cwd=project_root,
            capture_output=True,
            text=True,
            check=False,
        )
    except FileNotFoundError:
        return [
            CheckResult(
                name="docker_compose_config",
                status="FAIL",
                summary="`docker` executable was not found on PATH.",
                details={},
            )
        ]

    if config_proc.returncode != 0:
        return [
            CheckResult(
                name="docker_compose_config",
                status="FAIL",
                summary="docker compose config --quiet failed.",
                details={
                    "returncode": config_proc.returncode,
                    "stderr": config_proc.stderr.strip()[-500:],
                },
            )
        ]

    results = [
        CheckResult(
            name="docker_compose_config",
            status="PASS",
            summary="docker compose config --quiet succeeded.",
            details={},
        )
    ]

    ps_proc = subprocess.run(
        ["docker", "compose", "ps", "--format", "json"],
        cwd=project_root,
        capture_output=True,
        text=True,
        check=False,
    )
    if ps_proc.returncode != 0:
        results.append(
            CheckResult(
                name="docker_compose_services",
                status="WARN",
                summary="Unable to query running containers via `docker compose ps`.",
                details={
                    "returncode": ps_proc.returncode,
                    "stderr": ps_proc.stderr.strip()[-500:],
                },
            )
        )
        return results

    service_states = _parse_compose_ps_json(ps_proc.stdout)
    running = [svc for svc in EXPECTED_SERVICES if service_states.get(svc) == "running"]
    not_running = [svc for svc in EXPECTED_SERVICES if service_states.get(svc) != "running"]

    if not service_states:
        results.append(
            CheckResult(
                name="docker_compose_services",
                status="WARN",
                summary=(
                    "No containers are currently running. "
                    "Start with `docker compose up -d --build`."
                ),
                details={"running": [], "not_running": list(EXPECTED_SERVICES)},
            )
        )
    elif not_running:
        results.append(
            CheckResult(
                name="docker_compose_services",
                status="WARN",
                summary=(
                    f"{len(running)}/{len(EXPECTED_SERVICES)} core services running; "
                    f"not running: {', '.join(not_running)}."
                ),
                details={"running": running, "not_running": not_running, "states": service_states},
            )
        )
    else:
        results.append(
            CheckResult(
                name="docker_compose_services",
                status="PASS",
                summary=f"All {len(EXPECTED_SERVICES)} core Docker services are running.",
                details={"running": running, "states": service_states},
            )
        )
    return results


def run_reference_tests(project_root: Path) -> CheckResult:
    """Run the reference `clients` pipeline tests inside the `spark-master` container."""
    try:
        proc = subprocess.run(
            [
                "docker",
                "compose",
                "run",
                "--rm",
                "spark-master",
                "pytest",
                "-v",
                "tests/test_clients_pipeline.py",
            ],
            cwd=project_root,
            capture_output=True,
            text=True,
            check=False,
        )
    except FileNotFoundError:
        return CheckResult(
            name="reference_tests",
            status="FAIL",
            summary="Cannot run reference tests: `docker` executable was not found on PATH.",
            details={},
        )

    if proc.returncode != 0:
        return CheckResult(
            name="reference_tests",
            status="FAIL",
            summary="Reference clients tests failed inside spark-master.",
            details={
                "returncode": proc.returncode,
                "stdout": proc.stdout.strip()[-800:],
                "stderr": proc.stderr.strip()[-500:],
            },
        )
    return CheckResult(
        name="reference_tests",
        status="PASS",
        summary="Reference clients pipeline tests passed inside spark-master.",
        details={"returncode": 0},
    )


def run_diagnostics(
    project_root: Path,
    *,
    skip_docker: bool = False,
    skip_data: bool = False,
    verify_checksums: bool = False,
    run_tests: bool = False,
) -> list[CheckResult]:
    """Execute enabled Stack Doctor checks and return structured results."""
    results: list[CheckResult] = [
        check_project_structure(project_root),
        check_env_config(project_root),
    ]

    if skip_data:
        results.append(
            CheckResult(
                name="landing_data",
                status="SKIP",
                summary="Skipped landing data check (--skip-data).",
                details={},
            )
        )
    else:
        results.append(check_landing_data(project_root, run_verify_script=verify_checksums))

    if skip_docker:
        results.append(
            CheckResult(
                name="docker_compose",
                status="SKIP",
                summary="Skipped Docker Compose checks (--skip-docker).",
                details={},
            )
        )
    else:
        results.extend(check_docker_compose(project_root))

    if run_tests:
        if skip_docker:
            results.append(
                CheckResult(
                    name="reference_tests",
                    status="SKIP",
                    summary="Skipped reference tests because --skip-docker was set.",
                    details={},
                )
            )
        else:
            results.append(run_reference_tests(project_root))

    return results


def _format_human_report(project_root: Path, results: Sequence[CheckResult]) -> str:
    lines = [f"Stack Doctor Report (project_root={project_root})"]
    for item in results:
        lines.append(f"[{item.status}] {item.name}: {item.summary}")
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    """Create the CLI argument parser."""
    parser = argparse.ArgumentParser(
        description="Diagnose local spark-lakehouse-starter prerequisites and stack health."
    )
    parser.add_argument(
        "--project-root",
        type=Path,
        default=Path("."),
        help="Path to the spark-lakehouse-starter checkout (default: current directory).",
    )
    parser.add_argument(
        "--skip-docker",
        action="store_true",
        help="Skip Docker Compose configuration and container health checks.",
    )
    parser.add_argument(
        "--skip-data",
        action="store_true",
        help="Skip ./data/landing dataset folder checks.",
    )
    parser.add_argument(
        "--verify-checksums",
        action="store_true",
        help="Run scripts/download_data.py --verify-only after folder checks.",
    )
    parser.add_argument(
        "--run-tests",
        action="store_true",
        help="Run tests/test_clients_pipeline.py inside the spark-master container.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Print structured JSON output instead of plain text.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint for Stack Doctor."""
    args = build_parser().parse_args(argv)
    project_root = args.project_root.resolve()
    results = run_diagnostics(
        project_root,
        skip_docker=args.skip_docker,
        skip_data=args.skip_data,
        verify_checksums=args.verify_checksums,
        run_tests=args.run_tests,
    )

    if args.json:
        payload = {
            "project_root": str(project_root),
            "results": [asdict(item) for item in results],
        }
        print(json.dumps(payload, indent=2))
    else:
        print(_format_human_report(project_root, results))

    has_failure = any(item.status == "FAIL" for item in results)
    return 1 if has_failure else 0


if __name__ == "__main__":
    raise SystemExit(main())
