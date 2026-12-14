# Team5 Working Rules

For teammates and their coding agents working **on this repository**. Read `docs/BUILDING_SKILLS_AND_PLUGINS.md` before you write or change a skill.

## Who Owns Which Skill

| Owner | Skills |
| :--- | :--- |
| Hnin | `scd2-audit`, `dq-rule-authoring`, `leakage-audit` |
| Cli | `gold-kpi-verifier`, `airflow-backfill-planner` |
| Li | `spark-skew-inspector`, `ci-security-triage`, `bronze-silver-checklist` |

Agents: if you don't know which teammate you are working with, ask. Stop and check with them before you edit a skill they don't own.

## Branches and PRs

1. One skill = one branch = one PR into `main`, e.g. `feature/scd2-audit`.
2. Pull the latest `main` before you start a new branch.
3. Someone other than the skill's owner reviews each PR.
4. Agents: ask your teammate before you commit, push or open a PR.

## Avoiding Conflicts

5. For a skill, edit only `plugins/<plugin>/skills/<skill>/` and its own test file, `tests/test_<skill>.py` (with underscores).
6. Leave these for one final PR at the end: the root `README.md`, every plugin `README.md`, and all version numbers.
7. Ask the team before you add or rename a skill or plugin, change `pyproject.toml`, or change these rules. New or renamed skills also affect the shared catalogs and `tests/test_marketplace.py`.
8. Don't commit `uv.lock`. `uv run` creates it, and this repository doesn't track it.

## What Goes in a Skill

9. Only checklists, templates and read-only diagnostics. Never solved PySpark, SQL, DQ or Streamlit code from the course project.
10. Scripts use only the Python standard library.
11. No hardcoded local paths, secrets or `.env` values.
12. Treat the course project checkout as read-only while you work here.

## Before Every Commit

```bash
uv run python scripts/validate_marketplace.py
uv run pytest -v
uv run ruff check .
uv run ruff format --check .
```

Stage files by name instead of using `git add .`, and check `git status` first.
