# `spark-lakehouse-marketplace`

Cross-harness **Agent Plugins & Skills Marketplace** for [`spark-lakehouse-starter`](https://github.com/smoothgrinder/spark-lakehouse-starter), built by Team 5 on top of the course's marketplace starter.

Add this repository as a **marketplace** in your coding agent harness (GitHub Copilot CLI, Claude Code, OpenAI Codex, Cursor, Google Antigravity, or `npx skills`) and install the plugins into your `spark-lakehouse-starter` workspace. All 9 skills work: each one is a checklist plus a read-only diagnostic script that uses only the Python standard library.

> **Academic Integrity Boundary:** Skills and rules in this marketplace are **engineering checklists, diagnostics, and templates only**. They intentionally do **not** contain solved PySpark, SQL, DQ, or Streamlit solutions for course deliverables.

---

## Plugin Catalog

All plugins live under [`plugins/`](./plugins/) following the open **Agent Plugins 1.0** + **`SKILL.md`** layout, and are indexed across harness-specific root catalogs pointing to the same source folders.

| Plugin | Status | Included Skills | Target Domain |
| :--- | :--- | :--- | :--- |
| **`lakehouse-dev-ops`** | Working | `stack-doctor`, `ci-security-triage` | Local Docker stack, `.env` safety, 10 landing datasets, local CI and security scans |
| **`spark-medallion-coach`** | Working | `bronze-silver-checklist`, `spark-skew-inspector`, `scd2-audit` | Bronze and Silver checks, `VIP_CORP_001` join skew, SCD Type 2 history |
| **`dq-and-airflow-ops`** | Working | `airflow-backfill-planner`, `dq-rule-authoring` | Backfill planning and recovery, weekend `fx_rates`, DQ rules and `dq_audit_results` |
| **`lakehouse-reporting-ml`** | Working | `gold-kpi-verifier`, `leakage-audit` | 8 Gold marts, DuckDB/Streamlit reporting, churn target leakage and out-of-time test |

`stack-doctor` is the course's reference skill; the other eight were built by Team 5. See [`AGENTS.md`](./AGENTS.md) for who owns which skill.

---

## Install Marketplace → Install Plugins

### 1. GitHub Copilot CLI & VS Code

Catalog file: [`.github/plugin/marketplace.json`](./.github/plugin/marketplace.json)

```bash
# Add the marketplace from GitHub (or pass a local clone path)
copilot plugin marketplace add clirimtarekryeziu7-cell/spark-lakehouse-marketplace-Team5

# Browse available plugins
copilot plugin list --available

# Install the plugins you need
copilot plugin install lakehouse-dev-ops
copilot plugin install spark-medallion-coach
copilot plugin install dq-and-airflow-ops
copilot plugin install lakehouse-reporting-ml
```

### 2. Claude Code

Catalog file: [`.claude-plugin/marketplace.json`](./.claude-plugin/marketplace.json)

```text
# Add the marketplace inside Claude Code
/plugin marketplace add clirimtarekryeziu7-cell/spark-lakehouse-marketplace-Team5

# Install the plugins you need
/plugin install lakehouse-dev-ops@spark-lakehouse-marketplace
/plugin install spark-medallion-coach@spark-lakehouse-marketplace
/plugin install dq-and-airflow-ops@spark-lakehouse-marketplace
/plugin install lakehouse-reporting-ml@spark-lakehouse-marketplace
```

### 3. OpenAI Codex

Catalog file: [`.agents/plugins/marketplace.json`](./.agents/plugins/marketplace.json)

Clone this repository locally (or into `~/.agents/plugins/` / alongside `spark-lakehouse-starter`), then register or install plugins from `.agents/plugins/marketplace.json` (for example via `codex plugin marketplace add <local-path>` or pointing Codex at the local plugin directories under `./plugins/<name>`).

### 4. Cursor

Catalog file: [`.cursor-plugin/marketplace.json`](./.cursor-plugin/marketplace.json)

Register the repository or local clone in Cursor using `.cursor-plugin/marketplace.json`, or copy any skill directory into `.cursor/skills/` inside your `spark-lakehouse-starter` checkout.

### 5. Google Antigravity

Catalog file: [`.agents/plugins.json`](./.agents/plugins.json)

1. Install an individual plugin directly:
   ```bash
   agy plugin install ./plugins/lakehouse-dev-ops
   ```
2. Or clone `spark-lakehouse-marketplace` next to `spark-lakehouse-starter` and add `.agents/plugins.json` inside `spark-lakehouse-starter`:
   ```json
   {
     "entries": [
       {
         "path": "../spark-lakehouse-marketplace/plugins",
         "include_only": [
           "lakehouse-dev-ops",
           "spark-medallion-coach",
           "dq-and-airflow-ops",
           "lakehouse-reporting-ml"
         ]
       }
     ]
   }
   ```
   Leave out a plugin's folder name to skip it.

### 6. Universal `SKILL.md` / `npx skills` / Gemini CLI

Every skill folder (`plugins/<plugin>/skills/<skill>/`) follows the open `SKILL.md` specification:

```bash
# Install skills with Vercel's cross-agent skills CLI
npx skills add clirimtarekryeziu7-cell/spark-lakehouse-marketplace-Team5
```

Or copy individual skill folders directly into `.agents/skills/` or `.gemini/skills/` inside `spark-lakehouse-starter`.

---

## Workspace Rules Note

[`plugins/lakehouse-dev-ops/rules/AGENTS.md`](./plugins/lakehouse-dev-ops/rules/AGENTS.md) ships as plain Markdown (`rules/AGENTS.md`) and loads automatically when the plugin is enabled in Antigravity.

If your harness only auto-loads `SKILL.md` skills from plugins (and not `rules/AGENTS.md`), copy or merge those short guardrails into your `spark-lakehouse-starter` repository root (`AGENTS.md` or `.github/copilot-instructions.md`).

---

## Extending the Marketplace & Local Validation

- Read [`docs/BUILDING_SKILLS_AND_PLUGINS.md`](./docs/BUILDING_SKILLS_AND_PLUGINS.md) for authoring conventions and student lab exercises.
- Copy [`templates/plugin-template/`](./templates/plugin-template/) or [`templates/skill-template/`](./templates/skill-template/) to create new customizations.
- Validate all manifests, cross-harness catalogs, frontmatter, and links locally:

```bash
uv run python scripts/validate_marketplace.py
uv run pytest -v
uv run ruff check .
uv run ruff format --check .
```
