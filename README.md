# `spark-lakehouse-marketplace`

Cross-harness **Agent Plugins & Skills Marketplace** starter scaffold designed for students working on [`spark-lakehouse-starter`](https://github.com/smoothgrinder/spark-lakehouse-starter).

Students can add this repository as a **marketplace** in their preferred coding agent harness (GitHub Copilot CLI, Claude Code, OpenAI Codex, Cursor, Google Antigravity, or `npx skills`) and install individual plugins into their starter workspace—or fork the repository to evolve the `TODO` scaffolds into their own engineering runbooks.

> **Academic Integrity Boundary:** Skills and rules in this marketplace are **engineering checklists, diagnostics, and templates only**. They intentionally do **not** contain solved PySpark, SQL, DQ, or Streamlit solutions for course deliverables.

---

## Plugin Catalog

All plugins live under [`plugins/`](./plugins/) following the open **Agent Plugins 1.0** + **`SKILL.md`** layout, and are indexed across harness-specific root catalogs pointing to the same source folders.

| Plugin | Status | Included Skills | Target Domain |
| :--- | :--- | :--- | :--- |
| **`lakehouse-dev-ops`** | **Reference (Working)** | `stack-doctor` *(working)*, `ci-security-triage` *(TODO)* | Local Docker stack, `.env` safety, 10 landing datasets, CI/security |
| **`spark-medallion-coach`** | `TODO` Scaffold | `bronze-silver-checklist`, `spark-skew-inspector`, `scd2-audit` | Bronze metadata, Silver quarantine, `VIP_CORP_001` skew, SCD Type 2 |
| **`dq-and-airflow-ops`** | `TODO` Scaffold | `airflow-backfill-planner`, `dq-rule-authoring` | Incremental/holdout backfills, weekend `fx_rates`, `dq/checks.py` |
| **`lakehouse-reporting-ml`** | `TODO` Scaffold | `gold-kpi-verifier`, `leakage-audit` | 5 Gold marts, DuckDB/Streamlit checks, churn target-leakage audit |

---

## Install Marketplace → Install Plugins

### 1. GitHub Copilot CLI & VS Code

Catalog file: [`.github/plugin/marketplace.json`](./.github/plugin/marketplace.json)

```bash
# Add the marketplace from GitHub (or pass a local clone path)
copilot plugin marketplace add smoothgrinder/spark-lakehouse-marketplace

# Browse available plugins
copilot plugin list --available

# Install the working reference plugin (and any TODO scaffold plugins you want to customize)
copilot plugin install lakehouse-dev-ops
```

### 2. Claude Code

Catalog file: [`.claude-plugin/marketplace.json`](./.claude-plugin/marketplace.json)

```text
# Add the marketplace inside Claude Code
/plugin marketplace add smoothgrinder/spark-lakehouse-marketplace

# Install the reference plugin from the marketplace
/plugin install lakehouse-dev-ops@spark-lakehouse-marketplace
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
         "include_only": ["lakehouse-dev-ops"]
       }
     ]
   }
   ```
   When you finish customizing one of the `TODO` plugins, add its folder name to `include_only`.

### 6. Universal `SKILL.md` / `npx skills` / Gemini CLI

Every skill folder (`plugins/<plugin>/skills/<skill>/`) follows the open `SKILL.md` specification:

```bash
# Install skills with Vercel's cross-agent skills CLI
npx skills add smoothgrinder/spark-lakehouse-marketplace
```

Or copy individual skill folders directly into `.agents/skills/` or `.gemini/skills/` inside `spark-lakehouse-starter`.

---

## Workspace Rules Note

[`plugins/lakehouse-dev-ops/rules/AGENTS.md`](./plugins/lakehouse-dev-ops/rules/AGENTS.md) ships as plain Markdown (`rules/AGENTS.md`) and loads automatically when the plugin is enabled in Antigravity.

If your harness only auto-loads `SKILL.md` skills from plugins (and not `rules/AGENTS.md`), copy or merge those short guardrails into your `spark-lakehouse-starter` repository root (`AGENTS.md` or `.github/copilot-instructions.md`).

---

## Extending Scaffolds & Local Validation

- Read [`docs/BUILDING_SKILLS_AND_PLUGINS.md`](./docs/BUILDING_SKILLS_AND_PLUGINS.md) for authoring conventions and student lab exercises.
- Copy [`templates/plugin-template/`](./templates/plugin-template/) or [`templates/skill-template/`](./templates/skill-template/) to create new customizations.
- Validate all manifests, cross-harness catalogs, frontmatter, and links locally:

```bash
uv run python scripts/validate_marketplace.py
uv run pytest -v
uv run ruff check .
uv run ruff format --check .
```
