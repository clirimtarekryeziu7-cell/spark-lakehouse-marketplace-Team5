#!/usr/bin/env python3
"""Run the checks of spark-lakehouse-starter's `.github/workflows/ci.yml` before pushing.

    run_ci_checks.py                 # repo safety and the lint-and-uv job
    run_ci_checks.py --all           # also the tests and the three security scans

Everything runs on a temporary clone, so it sees what GitHub would see (no .env, no data/) and
your project folder is not written to. A check that did not run is reported as SKIPPED.
Exit code: 0 all passed, 1 something failed, 2 nothing failed but not everything ran,
3 the checks could not start.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path

WORKFLOW = ".github/workflows/ci.yml"
SPARK_IMAGE = "spark-lakehouse-spark:3.5.5"  # built by the project's docker compose
# Keep a fixed version: some Trivy releases of March 2026 were malicious (GHSA-69fq-xp46-6x23).
TRIVY_IMAGE = "aquasec/trivy:0.70.0"  # default of the trivy-action version below
TRIVY_ACTION = "aquasecurity/trivy-action@v0.36.0"
SEMGREP_IMAGE = "semgrep/semgrep:latest"  # the workflow uses latest too
PYTHON = "3.11"
TAIL_LINES = 30
SENSITIVE = (".env", "data/probe", "lakehouse/probe", "logs/probe")

# The commands of the workflow that this script reproduces. A difference is reported.
KNOWN_COMMANDS = {
    "lint-and-uv": [
        "uv lock --check",
        "uv sync --frozen --dev",
        "uv run ruff check .",
        "uv run ruff format --check .",
        "bash -n scripts/download_data.sh",
        "docker compose config --quiet",
    ],
    "unit-tests": ["uv sync --frozen --dev", "uv run pytest -v"],
}
GITLEAKS_COMMAND = "gitleaks git --verbose --redact --config .gitleaks.toml ."
# The scan runs whatever the workflow lists; these are only compared, so a change is noticed.
SEMGREP_CONFIGS = ["p/python", "p/dockerfile", "p/docker-compose", "p/secrets"]
TRIVY_SETTINGS = [
    "scan-type: fs",
    "scan-ref: .",
    "scanners: vuln,secret",
    "format: table",
    'exit-code: "1"',
    "ignore-unfixed: true",
    "severity: CRITICAL,HIGH",
    "scan-type: config",
    "scan-ref: .",
    "format: table",
    'exit-code: "1"',
    "severity: CRITICAL,HIGH",
]
JOBS = ("lint-and-uv", "unit-tests", "gitleaks", "semgrep", "trivy")


@dataclass
class Done:
    code: int
    out: str = ""
    err: str = ""


@dataclass
class Result:
    job: str
    step: str
    status: str  # PASS, FAIL, SKIPPED or WARN
    detail: str = ""


Runner = Callable[..., Done]


def run_command(cmd: list[str], cwd: Path | None = None, timeout: int = 900) -> Done:
    env = {key: value for key, value in os.environ.items() if key != "VIRTUAL_ENV"}
    # Same Python as the workflow, and no silent downloads of another one.
    env.update(UV_PYTHON=PYTHON, UV_PYTHON_DOWNLOADS="never", GIT_TERMINAL_PROMPT="0")
    try:
        done = subprocess.run(
            cmd, cwd=cwd, env=env, capture_output=True, text=True, errors="replace", timeout=timeout
        )
    except FileNotFoundError:
        return Done(127, err=f"{cmd[0]} is not installed")
    except subprocess.TimeoutExpired:
        return Done(124, err=f"timed out after {timeout} s")
    return Done(done.returncode, done.stdout, done.stderr)


def tail(done: Done) -> str:
    lines = (done.out + "\n" + done.err).strip().splitlines()
    return "\n".join(lines[-TAIL_LINES:])


def causes(done: Done) -> str:
    """Java root causes, which a long pytest log hides far above its last lines."""
    pattern = r"Caused by: [\w.]+(?:Exception|Error)\b|java\.lang\.OutOfMemoryError[: \w]{0,40}"
    found = dict.fromkeys(re.findall(pattern, done.out + "\n" + done.err))
    return "".join(f"{line}\n" for line in list(found)[:5])


# ---------------------------------------------------------------- workflow file


def parse_workflow(text: str) -> dict[str, dict[str, list[str]]]:
    """Commands, `uses:` and `with:` values per job. Enough for this workflow, not full YAML."""
    jobs: dict[str, dict[str, list[str]]] = {}
    lines = text.splitlines()
    job = None
    in_jobs = False
    i = 0
    while i < len(lines):
        line = lines[i]
        i += 1
        if re.match(r"^\S", line):
            in_jobs = line.startswith("jobs:")
            continue
        if not in_jobs:
            continue
        if match := re.match(r"^  ([\w-]+):\s*$", line):
            job = jobs.setdefault(match[1], {"run": [], "uses": [], "settings": [], "env": []})
            continue
        if job is None:
            continue
        if match := re.match(r"^(\s*)(?:- )?run:\s*(.*)$", line):
            value = match[2].strip()
            if value not in ("|", ">", "|-", ">-"):
                job["run"].append(value)
                continue
            indent = len(match[1])
            block = []
            while i < len(lines) and (
                not lines[i].strip() or len(lines[i]) - len(lines[i].lstrip()) > indent
            ):
                block.append(lines[i].strip())
                i += 1
            joined = re.sub(r"\s*\\\n\s*", " ", "\n".join(block))
            job["run"] += [c for c in joined.splitlines() if c]
        elif match := re.match(r"^\s*(?:- )?uses:\s*(\S+)", line):
            job["uses"].append(match[1])
        elif re.match(r"^\s*(scan-type|scan-ref|scanners|format|exit-code|ignore-unfixed"
                      r"|severity):\s", line):  # fmt: skip
            job["settings"].append(line.strip())
        elif match := re.match(r'^\s*GITLEAKS_VERSION:\s*"?([\d.]+)"?', line):
            job["env"].append(match[1])
    return jobs


def semgrep_configs(jobs: dict) -> list[str]:
    commands = jobs.get("semgrep", {}).get("run", [])
    return re.findall(r"--config[ =](\S+)", " ".join(commands))


def drift(jobs: dict) -> list[str]:
    """What the workflow does differently from what this script runs."""
    out = [f"job `{name}` is not reproduced" for name in jobs if name not in JOBS]
    out += [f"job `{name}` is no longer in the workflow" for name in JOBS if name not in jobs]
    for name, known in KNOWN_COMMANDS.items():
        if name not in jobs:
            continue
        actual = jobs[name]["run"]
        out += [f"{name}: not run here: {c}" for c in actual if c not in known]
        out += [f"{name}: no longer in the workflow: {c}" for c in known if c not in actual]
    if "gitleaks" in jobs and GITLEAKS_COMMAND not in jobs["gitleaks"]["run"]:
        out.append("gitleaks: the scan command changed")
    if "semgrep" in jobs:
        configs = " ".join(f"--config {c}" for c in SEMGREP_CONFIGS)
        if jobs["semgrep"]["run"] != [f"semgrep scan {configs} --error --metrics=off"]:
            out.append("semgrep: the scan command changed")
    if "trivy" in jobs:
        if jobs["trivy"]["settings"] != TRIVY_SETTINGS:
            out.append("trivy: the scan settings changed")
        if set(jobs["trivy"]["uses"]) - {"actions/checkout@v4"} != {TRIVY_ACTION}:
            out.append(f"trivy: the action is no longer {TRIVY_ACTION}")
    return out


# ---------------------------------------------------------------- snapshot


def git(run: Runner, repo: Path, *args: str) -> str:
    done = run(["git", "-C", str(repo), *args])
    if done.code:
        raise RuntimeError(f"git {args[0]} failed: {tail(done)}")
    return done.out


def commit_all(run: Runner, repo: Path, message: str) -> None:
    git(run, repo, "add", "-A")
    identity = ["-c", "user.name=ci-triage", "-c", "user.email=ci-triage@localhost"]
    git(run, repo, *identity, "commit", "-q", "--no-verify", "--allow-empty", "-m", message)


def make_snapshot(
    run: Runner, project: Path, target: Path, ref: str, worktree: bool, merge: str | None
) -> list[str]:
    """Clone the project at `ref` into `target`; return notes about what is included."""
    sha = git(run, project, "rev-parse", "--verify", f"{ref}^{{commit}}").strip()
    done = run(["git", "clone", "-q", "--no-hardlinks", str(project), str(target)])
    if done.code:
        raise RuntimeError(f"git clone failed: {tail(done)}")
    git(run, target, "checkout", "-q", "--detach", sha)
    notes = [f"checking commit {sha[:7]} ({ref})"]
    changed = git(run, project, "diff", "--name-only", "--no-renames", "-z", "HEAD").split("\0")
    changed += git(run, project, "ls-files", "-z", "--others", "--exclude-standard").split("\0")
    changed = sorted(set(filter(None, changed)))
    if worktree:
        for name in changed:
            source, copy = project / name, target / name
            if source.is_file() or source.is_symlink():
                copy.parent.mkdir(parents=True, exist_ok=True)
                copy.unlink(missing_ok=True)
                shutil.copy2(source, copy, follow_symlinks=False)
            elif not source.exists():
                copy.unlink(missing_ok=True)
        commit_all(run, target, "uncommitted changes")
        notes.append(f"plus {len(changed)} uncommitted file(s)")
    elif changed:
        notes.append(f"{len(changed)} uncommitted file(s) NOT checked (use --worktree)")
    if merge:
        other = git(run, project, "rev-parse", "--verify", f"{merge}^{{commit}}").strip()
        identity = ["-c", "user.name=ci-triage", "-c", "user.email=ci-triage@localhost"]
        git(run, target, *identity, "merge", "-q", "--no-edit", other)
        notes.append(f"merged with {merge} {other[:7]} as last fetched, like a pull request")
    return notes


# ---------------------------------------------------------------- checks


def command_result(job: str, step: str, done: Done) -> Result:
    if done.code == 0:
        return Result(job, step, "PASS")
    if done.code == 127 or "No interpreter found" in done.err:
        return Result(job, step, "SKIPPED", tail(done))
    return Result(job, step, "FAIL", causes(done) + tail(done))


def repo_safety(run: Runner, repo: Path) -> list[Result]:
    """Not part of the workflow: keep secrets and data out of Git."""
    open_paths = [
        p.removesuffix("probe").rstrip("/")
        for p in SENSITIVE
        if run(["git", "-C", str(repo), "check-ignore", "-q", "--no-index", p]).code
    ]
    ignored = Result("repo-safety", ".gitignore covers .env, data/, lakehouse/, logs/", "PASS")
    if open_paths:
        ignored.status, ignored.detail = "FAIL", "not ignored: " + ", ".join(open_paths)
    specs = [":(glob)**/.env", ":(glob)**/.env.*", "data", "lakehouse", "logs"]
    log = ["log", "--all", "--format=", "--name-only", "--diff-filter=A", "--"]
    found = sorted(
        {
            name
            for name in git(run, repo, *log, *specs).splitlines()
            if name and not name.endswith((".env.example", ".gitkeep", "README.md"))
        }
    )
    history = Result("repo-safety", "no .env or data files in Git history", "PASS")
    if found:
        history.status, history.detail = "FAIL", "\n".join(found[:TAIL_LINES])
    return [ignored, history]


def bash_problem(run: Runner, repo: Path) -> str:
    """Why `bash` cannot be used, or an empty string.

    On Windows, `bash` can be the stub of WSL: it exists but cannot run anything until a Linux
    distribution is installed. Asking it to do nothing tells that apart from a real script error.
    """
    done = run(["bash", "-c", "exit 0"], cwd=repo)
    if done.code == 0:
        return ""
    return "bash does not work here (on Windows it needs WSL with a Linux distribution)"


def lint_job(run: Runner, repo: Path) -> list[Result]:
    problem = ""
    if any(command.startswith("bash ") for command in KNOWN_COMMANDS["lint-and-uv"]):
        problem = bash_problem(run, repo)
    results = []
    for command in KNOWN_COMMANDS["lint-and-uv"]:
        if problem and command.startswith("bash "):
            results.append(Result("lint-and-uv", command, "SKIPPED", problem))
        else:
            results.append(command_result("lint-and-uv", command, run(command.split(), cwd=repo)))
    return results


def docker_problem(run: Runner, image: str) -> str:
    """Why `image` cannot be used, or an empty string."""
    if run(["docker", "info", "--format", "{{.ServerVersion}}"]).code:
        return "Docker is not running"
    if run(["docker", "image", "inspect", "--format", "{{.Id}}", image]).code:
        fix = "docker compose build" if image == SPARK_IMAGE else f"docker pull {image}"
        return f"image {image} is not on this computer; get it with: {fix}"
    return ""


def has_java_17(run: Runner) -> bool:
    done = run(["java", "-version"])
    return done.code == 0 and 'version "17' in done.out + done.err


def missing_modules(output: str) -> dict[str, str]:
    """Test files that pytest could not import because a package is absent."""
    pattern = (
        r"_ ERROR collecting (\S+\.py) _(?:(?!_ ERROR collecting).)*?"
        r"ModuleNotFoundError: No module named '([\w.]+)'"
    )
    return dict(re.findall(pattern, output, flags=re.DOTALL))


def tests_job(run: Runner, repo: Path) -> list[Result]:
    job = "unit-tests"
    sync = run(["uv", "sync", "--frozen", "--dev"], cwd=repo)
    if sync.code:
        return [command_result(job, "uv sync --frozen --dev", sync)]
    if has_java_17(run):
        done = run(["uv", "run", "pytest", "-v"], cwd=repo, timeout=2400)
        return [command_result(job, "uv run pytest -v", done)]
    # Without Java on this computer: Spark tests in the project's image, the rest with uv.
    step = f"pytest in {SPARK_IMAGE} (approximate: Python 3.10, CI has 3.11)"
    if problem := docker_problem(run, SPARK_IMAGE):
        return [Result(job, step, "SKIPPED", f"No Java 17 here, and {problem}")]
    # Offline, and with a host name that resolves, or Spark cannot start.
    base = ["docker", "run", "--rm", "--network", "none", "--hostname", "localhost"]
    base += ["-v", f"{repo}:/opt/workspace"]
    base += ["-w", "/opt/workspace", SPARK_IMAGE, "pytest", "-q", "-p", "no:cacheprovider"]
    done = run(base, timeout=2400)
    missing = missing_modules(done.out)
    if missing:
        done = run([*base, *[f"--ignore={name}" for name in missing]], timeout=2400)
    results = [command_result(job, step, done)]
    if missing:
        files = sorted(missing)
        here = run(["uv", "run", "pytest", "-q", "-p", "no:cacheprovider", *files], cwd=repo)
        packages = ", ".join(sorted(set(missing.values())))
        step = f"{len(files)} test file(s) needing {packages}, run with uv"
        result = command_result(job, step, here)
        if "Java Runtime" in here.out + here.err or "JAVA_HOME" in here.out + here.err:
            result = Result(job, step, "SKIPPED", "these need Java too: " + ", ".join(files))
        results.append(result)
    return results


def gitleaks_job(run: Runner, repo: Path, jobs: dict) -> list[Result]:
    versions = jobs.get("gitleaks", {}).get("env", [])
    if not versions:
        return [Result("gitleaks", "gitleaks git", "SKIPPED", "no version in the workflow")]
    image = f"zricethezav/gitleaks:v{versions[0]}"
    step = f"gitleaks {versions[0]} on the Git history"
    if problem := docker_problem(run, image):
        return [Result("gitleaks", step, "SKIPPED", problem)]
    cmd = ["docker", "run", "--rm", "--pull=never", "--network", "none", "-v", f"{repo}:/repo:ro"]
    cmd += [image, "git", "--verbose", "--redact", "--no-banner"]
    cmd += ["--config", "/repo/.gitleaks.toml", "/repo"]
    done = run(cmd)
    result = command_result("gitleaks", step, done)
    if done.code == 0 and re.search(r"\b0 commits scanned", done.err):
        return [Result("gitleaks", step, "FAIL", "gitleaks scanned no commits")]
    if done.code == 1:
        # Only the location: the full report also holds author names and addresses.
        keep = ("RuleID:", "File:", "Line:", "Commit:")
        lines = [line for line in done.out.splitlines() if line.startswith(keep)]
        result.detail = "\n".join(lines[:TAIL_LINES]) or tail(Done(1, err=done.err))
    return [result]


def _json_result(job: str, step: str, done: Done, findings: Callable[[dict], list[str]]) -> Result:
    """Turn a scanner's JSON report into locations only; matched text is never printed."""
    try:
        found = findings(json.loads(done.out))
    except (ValueError, KeyError, TypeError):
        status = "SKIPPED" if done.code in (125, 127) else "FAIL"
        return Result(
            job, step, status, "the scanner did not finish:\n" + tail(Done(1, "", done.err))
        )
    if found:
        return Result(job, step, "FAIL", "\n".join(found[:TAIL_LINES]))
    if done.code:
        return Result(job, step, "FAIL", tail(Done(done.code, "", done.err)))
    return Result(job, step, "PASS")


def semgrep_findings(report: dict) -> list[str]:
    if not report["paths"]["scanned"]:
        return ["semgrep scanned no files, so this proves nothing"]
    return [f"{r['path']}:{r['start']['line']}  {r['check_id']}" for r in report["results"]]


def trivy_findings(report: dict) -> list[str]:
    out = []
    for result in report.get("Results") or []:
        target = result["Target"]
        out += [
            f"{target}: {v['VulnerabilityID']} {v['PkgName']} {v['InstalledVersion']} "
            f"-> fixed in {v.get('FixedVersion', '?')}"
            for v in result.get("Vulnerabilities") or []
        ]
        out += [
            f"{target}:{s['StartLine']}  secret rule {s['RuleID']}"
            for s in result.get("Secrets") or []
        ]
        out += [
            f"{target}: {m['ID']} {m['Title']}"
            for m in result.get("Misconfigurations") or []
            if m.get("Status") == "FAIL"
        ]
    return out


def semgrep_job(run: Runner, repo: Path, jobs: dict) -> list[Result]:
    configs = semgrep_configs(jobs)
    step = "semgrep " + " ".join(configs)
    if not configs:
        return [Result("semgrep", "semgrep scan", "SKIPPED", "no rule sets in the workflow")]
    if problem := docker_problem(run, SEMGREP_IMAGE):
        return [Result("semgrep", step, "SKIPPED", problem)]
    cmd = ["docker", "run", "--rm", "--pull=never", "-v", f"{repo}:/src:ro", "-w", "/src"]
    cmd += ["-e", "GIT_CONFIG_COUNT=1", "-e", "GIT_CONFIG_KEY_0=safe.directory"]
    cmd += ["-e", "GIT_CONFIG_VALUE_0=*", SEMGREP_IMAGE, "semgrep", "scan"]
    for config in configs:
        cmd += ["--config", config]
    cmd += ["--error", "--metrics=off", "--json", "--quiet"]
    return [_json_result("semgrep", step, run(cmd), semgrep_findings)]


def trivy_job(run: Runner, repo: Path, cache: Path) -> list[Result]:
    steps = {
        "trivy fs (vulnerabilities, secrets)": [
            "fs",
            "--scanners",
            "vuln,secret",
            "--ignore-unfixed",
        ],  # fmt: skip
        "trivy config (Dockerfile, Compose)": ["config"],
    }
    if problem := docker_problem(run, TRIVY_IMAGE):
        return [Result("trivy", step, "SKIPPED", problem) for step in steps]
    results = []
    for step, args in steps.items():
        cmd = ["docker", "run", "--rm", "--pull=never", "-v", f"{repo}:/repo:ro", "-w", "/repo"]
        cmd += ["-v", f"{cache}:/root/.cache/trivy", TRIVY_IMAGE, *args]
        cmd += ["--severity", "CRITICAL,HIGH", "--exit-code", "1", "--format", "json"]
        cmd += ["--quiet", "/repo"]
        results.append(_json_result("trivy", step, run(cmd), trivy_findings))
    return results


def check(
    run: Runner, repo: Path, cache: Path, tests: bool, scanners: bool
) -> tuple[list[Result], list[str]]:
    path = repo / WORKFLOW
    if not path.is_file():
        raise RuntimeError(f"{WORKFLOW} is not in the checked commit")
    jobs = parse_workflow(path.read_text(encoding="utf-8"))
    warnings = drift(jobs)
    results = repo_safety(run, repo) + lint_job(run, repo)
    if tests:
        results += tests_job(run, repo)
    else:
        results.append(Result("unit-tests", "pytest", "SKIPPED", "not asked for (--tests)"))
    if scanners:
        results += gitleaks_job(run, repo, jobs)
        results += semgrep_job(run, repo, jobs)
        results += trivy_job(run, repo, cache)
    else:
        results += [
            Result(name, name, "SKIPPED", "not asked for (--scanners)")
            for name in ("gitleaks", "semgrep", "trivy")
        ]
    results += [Result("workflow", "same steps as ci.yml", "WARN", text) for text in warnings]
    return results, warnings


# ---------------------------------------------------------------- report


def exit_code(results: list[Result]) -> int:
    statuses = {r.status for r in results}
    if "FAIL" in statuses:
        return 1
    return 2 if statuses & {"SKIPPED", "WARN"} else 0


def report(results: list[Result], notes: list[str]) -> str:
    lines = [f"- {note}" for note in notes] + [""]
    for r in results:
        lines.append(f"{r.status:7}  [{r.job}] {r.step}")
        if r.detail and r.status != "PASS":
            lines += [f"           | {line}" for line in r.detail.splitlines()]
    count = {s: sum(r.status == s for r in results) for s in ("PASS", "FAIL", "SKIPPED", "WARN")}
    verdict = {
        0: "ALL CHECKS PASSED",
        1: "FAILED: see references/triage-table.md",
        2: "INCOMPLETE: nothing failed, but not everything was checked",
    }[exit_code(results)]
    totals = ", ".join(f"{n} {status}" for status, n in count.items())
    return "\n".join([*lines, "", f"{verdict}  ({totals})"])


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    parser.add_argument("--project", type=Path, default=Path.cwd(), help="project checkout")
    parser.add_argument("--ref", default="HEAD", help="commit to check")
    parser.add_argument("--worktree", action="store_true", help="include uncommitted changes")
    parser.add_argument("--merge", metavar="REF", help="merge REF first, e.g. origin/main")
    parser.add_argument("--tests", action="store_true", help="also run pytest (slow)")
    parser.add_argument("--scanners", action="store_true", help="also gitleaks, semgrep, trivy")
    parser.add_argument("--all", action="store_true", help="--tests and --scanners")
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    args = parser.parse_args(argv)
    if args.worktree and args.ref != "HEAD":
        parser.error("--worktree only works with the current commit (no --ref)")
    return args


def main(argv: list[str] | None = None, run: Runner = run_command) -> int:
    args = parse_args(argv)
    try:
        project = Path(git(run, args.project, "rev-parse", "--show-toplevel").strip())
        with tempfile.TemporaryDirectory(prefix="ci-triage-", ignore_cleanup_errors=True) as tmp:
            repo, cache = Path(tmp).resolve() / "repo", Path(tmp).resolve() / "trivy-cache"
            cache.mkdir()
            notes = make_snapshot(run, project, repo, args.ref, args.worktree, args.merge)
            results, _ = check(run, repo, cache, args.tests or args.all, args.scanners or args.all)
    except (RuntimeError, OSError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 3
    if args.json:
        print(json.dumps({"notes": notes, "results": [asdict(r) for r in results]}, indent=2))
    else:
        print(report(results, notes))
    return exit_code(results)


if __name__ == "__main__":
    raise SystemExit(main())
