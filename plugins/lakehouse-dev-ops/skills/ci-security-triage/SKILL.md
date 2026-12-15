---
name: ci-security-triage
description: >-
  Run the checks of spark-lakehouse-starter's GitHub workflow locally (uv lock, Ruff,
  pytest, Gitleaks, Semgrep, Trivy) and triage the failures without weakening them. Use
  before pushing or opening a pull request, when a CI job is red, or when a security scan
  reports a secret or a vulnerability.
---

# CI & Security Triage

Find out before GitHub does, and fix the cause rather than the check.

## 1. Run the checks

From the project checkout, with Python 3.11+ and `uv`:

```bash
python3 <this-skill>/scripts/run_ci_checks.py
```

That takes about a minute and covers repository safety and the `lint-and-uv` job. Before a
pull request, run everything (the tests take 15 minutes or more):

```bash
python3 <this-skill>/scripts/run_ci_checks.py --all --merge origin/main
```

| Flag | Effect |
| :--- | :--- |
| `--tests`, `--scanners`, `--all` | Add pytest, the three security scans, or both |
| `--merge origin/main` | Check the merge result, as a pull request does (`git fetch` first) |
| `--worktree` | Include uncommitted changes |
| `--ref <commit>` | Check an older commit, for example one that failed on GitHub |
| `--project <path>`, `--json` | Another checkout; machine-readable output |

[`run_ci_checks.py`](./scripts/run_ci_checks.py) works on a temporary clone. It does not write
to your project folder, and it does not see `.env`, `data/` or `lakehouse/`, just like GitHub.

## 2. Read the result

- [ ] `FAIL`: look it up in [the triage table](./references/triage-table.md).
- [ ] `SKIPPED`: that check did **not** run. Do not call the branch green.
- [ ] `WARN [workflow]`: `ci.yml` changed and the script no longer matches it. Read the
      workflow, run the new step by hand, and update the script.
- [ ] `ALL CHECKS PASSED`: everything ran. Check the limits below before trusting it fully.

## 3. One-time setup for the tests and scanners

- **Tests** use Java 17 if your computer has it. Otherwise they need Docker and the project's
  Spark image (`docker compose build`).
- **Scanners** need three Docker images. The script never downloads them by itself; it reports
  `SKIPPED` with the command. An agent must ask the user before pulling them.

| Image | Size on disk (arm64) |
| :--- | ---: |
| `zricethezav/gitleaks:v8.30.1` | 80 MB |
| `semgrep/semgrep:latest` | 1.7 GB |
| `aquasec/trivy:0.70.0` (plus a database download on each run) | 230 MB |

Remove them when you need the space; they can be pulled again:

```bash
docker rmi zricethezav/gitleaks:v8.30.1 semgrep/semgrep:latest aquasec/trivy:0.70.0
```

Keep the Trivy version fixed. In March 2026 attackers published malicious Trivy releases
([advisory GHSA-69fq-xp46-6x23](https://github.com/aquasecurity/trivy/security/advisories/GHSA-69fq-xp46-6x23)).

## 4. Rules

- Never make CI green by removing a step, lowering a severity or widening an allowlist.
- A leaked secret is leaked. Revoke it first; deleting the file does not help.
- Never print or paste secret values, `.env` contents or full scanner reports.
- Rewriting Git history affects your teammates. Agree on it together first.

## Limits

- Without Java 17, Spark tests run on the image's Python 3.10 (CI uses 3.11).
- `semgrep:latest` and the vulnerability database change over time, on GitHub as well.
- `--merge` uses the branches as you last fetched them.
- The script understands this course's workflow only. The quick checks were tried on macOS and on Windows
  (PowerShell); `--tests` and `--scanners` were tried on macOS only.
- Without a working `bash` (on Windows: no WSL with a Linux distribution), the shell-syntax step is
  SKIPPED. That was checked with a simulated failure, not on a Windows machine without WSL.
- GitHub-side problems (runner, cache, network) cannot be reproduced here.
