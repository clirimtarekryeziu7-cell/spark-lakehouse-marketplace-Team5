# `lakehouse-dev-ops`

Reference working plugin for bootstrapping, diagnosing, and maintaining the local `spark-lakehouse-starter` engineering environment.

## Included Components

- **`rules/AGENTS.md`** *(auto-loaded in Antigravity; copy or link for other harnesses)*: Guardrails for protecting secrets/data from Git commits, running PySpark inside Docker on Windows, and checking Ruff formatting before commits.
- **`skills/stack-doctor/`** *(Reference Skill)*: End-to-end diagnostic workflow with `./scripts/check_stack.py` to inspect `.env` configuration (without revealing secret values), landing zone folders, Docker Compose services, and the `clients` reference tests.
- **`skills/ci-security-triage/`**: Runs the checks of the project's GitHub workflow locally with `scripts/run_ci_checks.py` (uv lock, Ruff, pytest, Gitleaks, Semgrep, Trivy) and triages failures without weakening the checks.

## Quick Usage

Once installed in your coding agent harness, ask:
- *"Run stack-doctor against my spark-lakehouse-starter workspace to verify Docker, .env, and the 10 landing folders."*
- *"Help me run the reference clients unit tests inside Docker."*
- *"Run the CI checks locally before I push."*
