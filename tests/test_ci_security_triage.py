"""Tests for ci-security-triage: real Git on a tiny project, every other tool faked."""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = (
    Path(__file__).resolve().parents[1]
    / "plugins/lakehouse-dev-ops/skills/ci-security-triage/scripts/run_ci_checks.py"
)
spec = importlib.util.spec_from_file_location("run_ci_checks", SCRIPT)
ci = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = ci  # dataclass needs the module to be registered
spec.loader.exec_module(ci)

# The shape of the course workflow, without the install steps.
WORKFLOW = """\
name: CI & Security
jobs:
  lint-and-uv:
    steps:
      - uses: actions/checkout@v4
      - run: uv lock --check
      - run: uv sync --frozen --dev
      - run: uv run ruff check .
      - run: uv run ruff format --check .
      - run: bash -n scripts/download_data.sh
      - run: docker compose config --quiet
  unit-tests:
    steps:
      - run: uv sync --frozen --dev
      - run: uv run pytest -v
  gitleaks:
    steps:
      - env:
          GITLEAKS_VERSION: "8.30.1"
        run: |
          curl -fsSL "https://example.invalid/gitleaks.tar.gz" -o /tmp/gitleaks.tar.gz
      - run: gitleaks git --verbose --redact --config .gitleaks.toml .
  semgrep:
    steps:
      - run: |
          semgrep scan \\
            --config p/python \\
            --config p/dockerfile \\
            --config p/docker-compose \\
            --config p/secrets \\
            --error \\
            --metrics=off
  trivy:
    steps:
      - uses: aquasecurity/trivy-action@v0.36.0
        with:
          scan-type: fs
          scan-ref: .
          scanners: vuln,secret
          format: table
          exit-code: "1"
          ignore-unfixed: true
          severity: CRITICAL,HIGH
      - uses: aquasecurity/trivy-action@v0.36.0
        with:
          scan-type: config
          scan-ref: .
          format: table
          exit-code: "1"
          severity: CRITICAL,HIGH
"""

CLEAN_SEMGREP = json.dumps({"results": [], "paths": {"scanned": ["a.py"]}})


class Tools:
    """Run Git for real; answer every other command from `answers` (first match wins)."""

    def __init__(self, *answers: tuple[str, ci.Done]) -> None:
        self.answers = [
            *answers,
            ("semgrep scan", ci.Done(0, CLEAN_SEMGREP)),
            (ci.TRIVY_IMAGE + " fs", ci.Done(0, "{}")),
            (ci.TRIVY_IMAGE + " config", ci.Done(0, "{}")),
        ]
        self.calls: list[str] = []

    def __call__(self, cmd: list[str], cwd: Path | None = None, timeout: int = 900) -> ci.Done:
        if cmd[0] == "git":
            return ci.run_command(cmd, cwd, timeout)
        line = " ".join(cmd)
        self.calls.append(line)
        return next((done for text, done in self.answers if text in line), ci.Done(0))


def git(repo: Path, *args: str) -> str:
    identity = ["-c", "user.name=t", "-c", "user.email=t@localhost", "-c", "commit.gpgsign=false"]
    done = subprocess.run(
        ["git", "-C", str(repo), *identity, *args], check=True, capture_output=True, text=True
    )
    return done.stdout


def write(repo: Path, name: str, text: str) -> None:
    (repo / name).parent.mkdir(parents=True, exist_ok=True)
    (repo / name).write_text(text, encoding="utf-8")


@pytest.fixture
def project(tmp_path: Path) -> Path:
    repo = tmp_path / "project"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    write(repo, ".github/workflows/ci.yml", WORKFLOW)
    write(repo, ".gitignore", ".env\ndata/\nlakehouse/\nlogs/\n")
    write(repo, "app.py", "print('hello')\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "start")
    return repo


def statuses(output: str) -> dict[str, str]:
    lines = [line for line in output.splitlines() if "  [" in line]
    return {line.split("] ", 1)[1]: line.split()[0] for line in lines}


def test_the_course_workflow_is_reproduced() -> None:
    jobs = ci.parse_workflow(WORKFLOW)
    assert ci.drift(jobs) == []
    assert ci.semgrep_configs(jobs) == ci.SEMGREP_CONFIGS
    assert jobs["gitleaks"]["env"] == ["8.30.1"]


@pytest.mark.parametrize(
    ("old", "new", "expected"),
    [
        ("run: uv run pytest -v", "run: uv run pytest -v -x", "not run here: uv run pytest -v -x"),
        ("  trivy:", "  mypy:\n    steps:\n      - run: mypy .\n  trivy:", "job `mypy`"),
        ("severity: CRITICAL,HIGH", "severity: CRITICAL", "trivy: the scan settings"),
        ("--error ", "", "semgrep: the scan command"),
        ("--config p/secrets", "--config p/ci", "semgrep: the scan command"),
        ("            --config p/dockerfile \\\n", "", "semgrep: the scan command"),
        ("trivy-action@v0.36.0", "trivy-action@v0.99.0", "the action is no longer"),
    ],
)
def test_a_changed_workflow_is_reported(old: str, new: str, expected: str) -> None:
    assert old in WORKFLOW
    assert any(expected in text for text in ci.drift(ci.parse_workflow(WORKFLOW.replace(old, new))))


def test_only_committed_files_are_checked(project: Path, tmp_path: Path) -> None:
    write(project, ".env", "TOKEN=private\n")
    write(project, "new.py", "x = 1\n")
    (project / "app.py").unlink()
    before = git(project, "status", "--porcelain"), git(project, "rev-parse", "HEAD")

    committed = tmp_path / "a"
    notes = ci.make_snapshot(ci.run_command, project, committed, "HEAD", False, None)
    assert (committed / "app.py").exists() and not (committed / "new.py").exists()
    assert "2 uncommitted file(s) NOT checked" in notes[1]

    current = tmp_path / "b"
    ci.make_snapshot(ci.run_command, project, current, "HEAD", True, None)
    assert (current / "new.py").exists() and not (current / "app.py").exists()
    assert not (committed / ".env").exists() and not (current / ".env").exists()
    assert (git(project, "status", "--porcelain"), git(project, "rev-parse", "HEAD")) == before


def test_a_renamed_file_leaves_no_old_copy(project: Path, tmp_path: Path) -> None:
    git(project, "mv", "app.py", "main.py")
    ci.make_snapshot(ci.run_command, project, tmp_path / "c", "HEAD", True, None)
    assert (tmp_path / "c/main.py").exists() and not (tmp_path / "c/app.py").exists()


def test_merge_checks_what_a_pull_request_would(project: Path, tmp_path: Path) -> None:
    git(project, "switch", "-qc", "feature")
    git(project, "switch", "-q", "main")
    write(project, "from_main.py", "y = 1\n")
    git(project, "add", "-A")
    git(project, "commit", "-qm", "main moved on")
    git(project, "switch", "-q", "feature")
    merged = tmp_path / "merged"
    ci.make_snapshot(ci.run_command, project, merged, "HEAD", False, "main")
    assert (merged / "from_main.py").exists() and not (project / "from_main.py").exists()


def test_skipped_checks_are_never_reported_as_success(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert ci.main(["--project", str(project)], run=Tools()) == 2
    out = capsys.readouterr().out
    assert "INCOMPLETE" in out and "ALL CHECKS PASSED" not in out
    assert statuses(out)["pytest"] == "SKIPPED"


def test_a_bash_that_cannot_run_skips_the_syntax_step(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """On Windows without WSL, `bash` exists but fails for every command."""
    broken = (
        "bash -c",
        ci.Done(1, err="Windows Subsystem for Linux has no installed distributions"),
    )
    tools = Tools(broken, ("bash -n", ci.Done(1, err="no distributions")))
    ci.main(["--project", str(project)], run=tools)
    out = capsys.readouterr().out
    assert statuses(out)["bash -n scripts/download_data.sh"] == "SKIPPED"
    assert "needs WSL" in out
    assert not any(c.startswith("bash -n") for c in tools.calls)


def test_a_working_bash_still_fails_a_broken_script(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    tools = Tools(("bash -n", ci.Done(2, err="syntax error near unexpected token")))
    assert ci.main(["--project", str(project)], run=tools) == 1
    assert statuses(capsys.readouterr().out)["bash -n scripts/download_data.sh"] == "FAIL"


def test_everything_passing(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    tools = Tools()
    assert ci.main(["--project", str(project), "--all"], run=tools) == 0
    assert "ALL CHECKS PASSED" in capsys.readouterr().out
    assert any("--network none" in c and "gitleaks:v8.30.1" in c for c in tools.calls)
    assert any("--hostname localhost" in c and ci.SPARK_IMAGE in c for c in tools.calls)
    scans = [c for c in tools.calls if c.startswith("docker run") and "spark" not in c]
    assert len(scans) == 4 and all("--pull=never" in c for c in scans)


def test_a_failing_step_shows_its_output(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    tools = Tools(("ruff check", ci.Done(1, "app.py:1:1 F401 unused import")))
    assert ci.main(["--project", str(project)], run=tools) == 1
    out = capsys.readouterr().out
    assert statuses(out)["uv run ruff check ."] == "FAIL"
    assert "F401 unused import" in out


def test_the_java_cause_is_shown_above_a_long_log(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cause = "Caused by: org.apache.spark.memory.SparkOutOfMemoryError"
    log = f"{cause}: no memory\n{cause}\n" + "noise\n" * 100 + "2 failed"
    ci.main(["--project", str(project)], run=Tools(("ruff check", ci.Done(1, log))))
    assert capsys.readouterr().out.count(cause) == 1


@pytest.mark.parametrize(
    ("answer", "reason"),
    [
        (("docker info", ci.Done(1)), "Docker is not running"),
        (("image inspect", ci.Done(1)), "docker pull zricethezav/gitleaks:v8.30.1"),
    ],
)
def test_scanners_that_cannot_run_are_skipped(
    project: Path, capsys: pytest.CaptureFixture[str], answer: tuple, reason: str
) -> None:
    tools = Tools(answer)
    assert ci.main(["--project", str(project), "--scanners"], run=tools) == 2
    assert reason in capsys.readouterr().out
    assert not any(c.startswith("docker run") for c in tools.calls)


def test_an_env_file_in_history_fails_without_showing_it(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write(project, "sub/.env", "TOKEN=very-private-value\n")
    git(project, "add", "-f", "sub/.env")
    git(project, "commit", "-qm", "oops")
    git(project, "rm", "-q", "sub/.env")
    git(project, "commit", "-qm", "removed again")
    assert ci.main(["--project", str(project)], run=Tools()) == 1
    out = capsys.readouterr().out
    assert statuses(out)["no .env or data files in Git history"] == "FAIL"
    assert "sub/.env" in out and "very-private-value" not in out


def test_missing_gitignore_entries_fail(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    write(project, ".gitignore", ".env\n")
    git(project, "commit", "-qam", "weaker ignore")
    assert ci.main(["--project", str(project)], run=Tools()) == 1
    assert "not ignored: data, lakehouse, logs" in capsys.readouterr().out


def test_scanner_reports_show_places_not_secrets(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    secret = "very-private-value"
    gitleaks = f"Finding: {secret}\nRuleID:      github-pat\nFile:        a.py\nEmail: a@b.c\n"
    semgrep = {
        "paths": {"scanned": ["a.py"]},
        "results": [
            {"path": "a.py", "start": {"line": 4}, "check_id": "rule.x", "extra": {"lines": secret}}
        ],
    }
    trivy = {"Results": [{"Target": "a.py", "Secrets": [
        {"RuleID": "github-pat", "StartLine": 4, "Match": secret}]}]}  # fmt: skip
    tools = Tools(
        ("gitleaks:v8.30.1 git", ci.Done(1, gitleaks)),
        ("semgrep scan", ci.Done(1, json.dumps(semgrep))),
        (ci.TRIVY_IMAGE + " fs", ci.Done(1, json.dumps(trivy))),
    )
    assert ci.main(["--project", str(project), "--scanners"], run=tools) == 1
    out = capsys.readouterr().out
    assert "a.py:4  rule.x" in out and "secret rule github-pat" in out and "File:" in out
    assert secret not in out and "a@b.c" not in out


@pytest.mark.parametrize(
    "answer",
    [
        ("semgrep scan", ci.Done(2, "", "could not download rules")),
        ("semgrep scan", ci.Done(0, json.dumps({"results": [], "paths": {"scanned": []}}))),
        ("gitleaks:v8.30.1 git", ci.Done(0, "", "INF 0 commits scanned.")),
    ],
    ids=["broken scanner", "no files scanned", "no commits scanned"],
)
def test_an_empty_or_broken_scan_is_not_a_pass(
    project: Path, capsys: pytest.CaptureFixture[str], answer: tuple
) -> None:
    assert ci.main(["--project", str(project), "--scanners"], run=Tools(answer)) == 1


def test_files_the_spark_image_cannot_import_run_with_uv(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    collection_error = (
        "_________ ERROR collecting tests/test_view.py _________\n"
        "ImportError while importing test module\n"
        "E   ModuleNotFoundError: No module named 'pandas'\n"
    )

    class SparkImage(Tools):
        def __call__(self, cmd, cwd=None, timeout=900):
            done = super().__call__(cmd, cwd, timeout)
            line = " ".join(cmd)
            if ci.SPARK_IMAGE in line and " pytest " in line and "--ignore" not in line:
                return ci.Done(2, collection_error)
            return done

    tools = SparkImage()
    assert ci.main(["--project", str(project), "--tests"], run=tools) == 2  # scanners not asked
    assert any("--ignore=tests/test_view.py" in c for c in tools.calls)
    assert "uv run pytest -q -p no:cacheprovider tests/test_view.py" in tools.calls
    assert "needing pandas, run with uv" in capsys.readouterr().out


def test_java_17_runs_the_workflow_command(project: Path) -> None:
    tools = Tools(("java -version", ci.Done(0, "", 'openjdk version "17.0.1"')))
    ci.main(["--project", str(project), "--tests"], run=tools)
    assert "uv run pytest -v" in tools.calls
    assert not any(ci.SPARK_IMAGE in c for c in tools.calls)


def test_a_folder_that_is_not_the_project_is_explained(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert ci.main(["--project", str(tmp_path)], run=Tools()) == 3
    assert capsys.readouterr().err.startswith("ERROR:")
