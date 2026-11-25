# `my-lakehouse-plugin` (Plugin Template)

Copy this directory to `plugins/<your-plugin-name>/` to create a new cross-harness plugin.

## Setup Checklist

1. Replace `"name"` and `"description"` in `plugin.json` (keep `name` identical to the folder name).
2. Customize `rules/AGENTS.md` (plain Markdown, no YAML frontmatter) or remove `rules/` if not needed.
3. Rename `skills/example-skill/` to match your skill's `name` in `SKILL.md`.
4. Register the new plugin in all root marketplace catalogs (`.github/plugin/marketplace.json`, `.claude-plugin/marketplace.json`, `.cursor-plugin/marketplace.json`, `.agents/plugins/marketplace.json`, and `.agents/plugins.json`).
5. Run `scripts/validate_marketplace.py` to verify schemas and links.
