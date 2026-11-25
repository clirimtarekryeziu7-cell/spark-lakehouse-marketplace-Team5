# Lakehouse Workspace Guardrails

Follow these project rules whenever working on `spark-lakehouse-starter` or extending course marketplace plugins:

1. **Never commit raw data or credentials:**
   - Keep `./data/`, `./lakehouse/`, `./logs/`, and `.env` untracked and ignored by Git.
   - Never print, echo, or paste secret values from `.env` (`R2_*`, `AWS_*`, tokens, or passwords) into chat, logs, tests, or documentation. Report only whether keys are `SET` or `MISSING`.

2. **Run Spark and PySpark tests inside Docker on Windows:**
   - Avoid running `spark-submit` or PySpark `pytest` directly on a Windows host (to prevent missing `winutils.exe` and JVM version mismatches).
   - Use `docker compose exec spark-master spark-submit ...` and `docker compose run --rm spark-master pytest -v`.

3. **Run local lint and format checks before committing:**
   - Run `ruff check .` and `ruff format --check .` (or `uv run --no-project --with ruff ruff ...`) and ensure `uv.lock` remains consistent in `spark-lakehouse-starter`.

4. **Keep marketplace plugins free of assignment solutions:**
   - Store engineering checklists, diagnostic helpers, and verification workflows in plugins/skills—never copy-paste solutions for student `TODO` deliverables (`employees` SCD2, `timesheets`, `fx_rates`, `invoices`, `expenses`, `crm_events`, `employee_surveys`, Gold marts, `dq/checks.py`, or Streamlit charts).
