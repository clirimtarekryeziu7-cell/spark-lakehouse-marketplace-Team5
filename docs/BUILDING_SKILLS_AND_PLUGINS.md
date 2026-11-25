# Building & Extending Course Plugins and Skills

This guide explains how `spark-lakehouse-marketplace` packages skills and rules cleanly across coding agent harnesses—and how students should extend the `TODO` scaffolds for `spark-lakehouse-starter`.

---

## 1. Repository Architecture (Single Source of Truth)

All plugin contents live once under `plugins/<plugin-name>/`:

```text
plugins/<plugin-name>/
├── plugin.json                # Strict Agent Plugins 1.0 metadata manifest
├── README.md                  # Human-facing plugin documentation
├── assets/logo.svg            # Square high-contrast icon (128x128)
├── rules/AGENTS.md            # Optional workspace guardrails (no YAML frontmatter!)
└── skills/<skill-name>/
    ├── SKILL.md               # Required: YAML frontmatter + concise workflow
    ├── scripts/               # Optional pure-stdlib diagnostic helpers
    └── references/            # Optional lookup tables & checklists
```

Thin catalog indexes at the repository root point different harnesses to those exact folders:
- `.github/plugin/marketplace.json` — GitHub Copilot CLI & VS Code
- `.claude-plugin/marketplace.json` — Claude Code
- `.cursor-plugin/marketplace.json` — Cursor
- `.agents/plugins/marketplace.json` — OpenAI Codex
- `.agents/plugins.json` — Google Antigravity workspace plugin discovery (`include_only`)

---

## 2. Authoring Rules & Schema Constraints

1. **Strict `plugin.json` (Agent Plugins 1.0):**
   - `$schema` must equal `"https://agent-plugins.org/schemas/1.0.0/plugin.schema.json"`.
   - `name` must be lowercase kebab-case and match the parent directory name.
   - Only allowed top-level keys: `$schema`, `name`, `version`, `description`, `author` (object), `homepage`, `repository`, `license`, `keywords`, `extensions`.
   - Never declare `skills`, `agents`, or `mcpServers` inline inside `plugin.json`, and never add harness-only top-level keys (`disabled`, `suggestedPrompts`, `displayName`, `logo`).
2. **Valid `SKILL.md` Frontmatter:**
   - Start with YAML frontmatter containing `name` (lowercase kebab-case, `<= 64` chars, matching directory name) and a clear third-person `description` telling agents *what* the skill does and *when* to activate it.
   - Keep `SKILL.md` concise; link `./references/*.md` and `./scripts/*.py` using relative paths inside the same skill folder.
3. **Plain Markdown `rules/AGENTS.md`:**
   - Do **not** add YAML frontmatter (`---`) to `rules/AGENTS.md`, and keep each rule file concise (`<= 24,000` bytes).
4. **Hooks Placement:**
   - If you ever add lifecycle hooks (`hooks.json`), place `hooks.json` directly at `plugins/<plugin-name>/hooks.json` (not `hooks/hooks.json`).
5. **Security & Academic Integrity:**
   - Never print secret values from `.env` (`R2_*`, `AWS_*`) or hardcode credentials in scripts/tests.
   - Never use `shell=True` in Python diagnostic scripts.
   - Keep skills focused on **checklists, diagnostics, and verification workflows**—never paste solved PySpark/SQL/Streamlit homework deliverables into plugins.

---

## 3. Creating or Extending a Plugin

1. **Start from a template:**
   - New plugin: copy `templates/plugin-template/` to `plugins/<your-plugin-name>/`.
   - New skill inside an existing plugin: copy `templates/skill-template/` to `plugins/<plugin-name>/skills/<your-skill-name>/`.
2. **Update all root marketplace catalogs** whenever you add or rename a plugin or skill (especially `.claude-plugin/marketplace.json`'s `skills` array and the `plugins` list in `.github/plugin/marketplace.json`, `.cursor-plugin/marketplace.json`, and `.agents/plugins/marketplace.json`).
3. **Validate before committing:**
   ```bash
   uv run python scripts/validate_marketplace.py
   uv run pytest -v
   uv run ruff check .
   uv run ruff format --check .
   ```

---

## 4. Suggested Student Lab Exercises

1. **Extend `ci-security-triage`:** Add a diagnostic helper in `plugins/lakehouse-dev-ops/skills/ci-security-triage/scripts/` that checks `.gitignore` coverage and runs local Ruff/lockfile checks against `spark-lakehouse-starter`.
2. **Automate `bronze-silver-checklist`:** Add a read-only `./scripts/` inspector that checks Bronze technical metadata columns (`_batch_date`, `_ingested_at`, `_source_file`) and compares 14-day table counts against `docs/SANITY_CHECKS.md`.
3. **Build `spark-skew-inspector` REST helper:** Write a read-only Python script querying Spark History Server (`http://localhost:18080/api/v1/applications`) to summarize min/median/p75/max task durations for `docs/architecture.md`.
4. **Formalize `dq-rule-authoring`:** Add a checklist + unit-test template reminding teammates how to wire new `dq/checks.py` functions into `dags/medallion_daily_dag.py` gates.
5. **Create a custom team plugin:** Use `templates/plugin-template/` to bundle your team's Streamlit/DuckDB verification workflow (`gold-kpi-verifier` + `leakage-audit`) and enable it in `.agents/plugins.json`.
