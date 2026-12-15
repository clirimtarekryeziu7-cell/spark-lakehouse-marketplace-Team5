"""Tests for `scripts/validate_marketplace.py`."""

from __future__ import annotations

import ast
import json
import shutil
import sys
from pathlib import Path

from scripts.validate_marketplace import AGENT_PLUGINS_SCHEMA, validate_repository

REPO_ROOT = Path(__file__).resolve().parent.parent


def _copy_marketplace_repo(tmp_path: Path) -> Path:
    repo_copy = tmp_path / "marketplace"
    repo_copy.mkdir()
    folders = (
        ".github",
        ".claude-plugin",
        ".cursor-plugin",
        ".agents",
        "plugins",
        "templates",
    )
    for folder in folders:
        shutil.copytree(REPO_ROOT / folder, repo_copy / folder)
    return repo_copy


def test_repository_is_valid() -> None:
    summary = validate_repository(REPO_ROOT)
    errors = [issue for issue in summary.issues if issue.severity == "ERROR"]
    assert errors == []
    assert summary.plugin_count == 4
    assert summary.skill_count == 9
    assert summary.catalog_count == 5


def test_skill_scripts_import_only_the_standard_library() -> None:
    """Skill scripts must run without installing anything (AGENTS.md rule 10).

    The dev dependencies include DuckDB for the tests, so an `import duckdb` in a script would
    otherwise pass every test.
    """
    scripts = sorted(REPO_ROOT.glob("plugins/*/skills/*/scripts/*.py"))
    assert scripts
    offenders = []
    for script in scripts:
        tree = ast.parse(script.read_text(encoding="utf-8"))
        modules = {
            alias.name
            for node in ast.walk(tree)
            if isinstance(node, ast.Import)
            for alias in node.names
        } | {
            node.module
            for node in ast.walk(tree)
            if isinstance(node, ast.ImportFrom) and node.module and node.level == 0
        }
        offenders += [
            f"{script.relative_to(REPO_ROOT).as_posix()}: {name}"
            for name in sorted(modules)
            if name.split(".")[0] not in sys.stdlib_module_names | {"__future__"}
        ]
    assert offenders == []


def test_rejects_disallowed_plugin_json_key(tmp_path: Path) -> None:
    repo = _copy_marketplace_repo(tmp_path)
    manifest_path = repo / "plugins" / "lakehouse-dev-ops" / "plugin.json"
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    data["suggestedPrompts"] = ["Not allowed under Agent Plugins 1.0"]
    manifest_path.write_text(json.dumps(data), encoding="utf-8")

    summary = validate_repository(repo)
    assert any("suggestedPrompts" in issue.message for issue in summary.issues)


def test_rejects_wrong_schema_and_mismatched_name(tmp_path: Path) -> None:
    repo = _copy_marketplace_repo(tmp_path)
    manifest_path = repo / "plugins" / "lakehouse-dev-ops" / "plugin.json"
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    data["$schema"] = "https://example.com/wrong.json"
    data["name"] = "wrong-plugin-name"
    manifest_path.write_text(json.dumps(data), encoding="utf-8")

    summary = validate_repository(repo)
    messages = "\n".join(issue.message for issue in summary.issues)
    assert AGENT_PLUGINS_SCHEMA in messages
    assert "must match directory name" in messages


def test_rejects_invalid_skill_frontmatter(tmp_path: Path) -> None:
    repo = _copy_marketplace_repo(tmp_path)
    skill_md = repo / "plugins" / "lakehouse-dev-ops" / "skills" / "stack-doctor" / "SKILL.md"
    skill_md.write_text("# Missing frontmatter\n", encoding="utf-8")

    summary = validate_repository(repo)
    assert any("YAML frontmatter" in issue.message for issue in summary.issues)

    skill_md.write_text('---\nname: wrong-name\ndescription: ""\n---\n# Body\n', encoding="utf-8")
    summary = validate_repository(repo)
    messages = "\n".join(issue.message for issue in summary.issues)
    assert "must match directory name" in messages
    assert "missing `description`" in messages


def test_rejects_broken_relative_skill_link(tmp_path: Path) -> None:
    repo = _copy_marketplace_repo(tmp_path)
    skill_md = repo / "plugins" / "lakehouse-dev-ops" / "skills" / "stack-doctor" / "SKILL.md"
    content = skill_md.read_text(encoding="utf-8")
    skill_md.write_text(
        content + "\n- Broken: [missing](./scripts/does_not_exist.py)\n",
        encoding="utf-8",
    )

    summary = validate_repository(repo)
    assert any("does_not_exist.py" in issue.message for issue in summary.issues)


def test_rejects_frontmatter_in_rules_agents_md(tmp_path: Path) -> None:
    repo = _copy_marketplace_repo(tmp_path)
    rules_md = repo / "plugins" / "lakehouse-dev-ops" / "rules" / "AGENTS.md"
    rules_md.write_text("---\ntrigger: always_on\n---\n# Rule\n", encoding="utf-8")

    summary = validate_repository(repo)
    assert any("without YAML frontmatter" in issue.message for issue in summary.issues)


def test_rejects_claude_catalog_drift(tmp_path: Path) -> None:
    repo = _copy_marketplace_repo(tmp_path)
    claude_path = repo / ".claude-plugin" / "marketplace.json"
    data = json.loads(claude_path.read_text(encoding="utf-8"))
    data["plugins"][0]["skills"] = ["./skills/stack-doctor"]
    claude_path.write_text(json.dumps(data), encoding="utf-8")

    summary = validate_repository(repo)
    assert any("skills mismatch" in issue.message for issue in summary.issues)


def test_rejects_cursor_catalog_extra_key(tmp_path: Path) -> None:
    repo = _copy_marketplace_repo(tmp_path)
    cursor_path = repo / ".cursor-plugin" / "marketplace.json"
    data = json.loads(cursor_path.read_text(encoding="utf-8"))
    data["plugins"][0]["version"] = "0.1.0"
    cursor_path.write_text(json.dumps(data), encoding="utf-8")

    summary = validate_repository(repo)
    assert any(
        "Disallowed Cursor marketplace entry key" in issue.message for issue in summary.issues
    )


def test_rejects_misplaced_hooks_json(tmp_path: Path) -> None:
    repo = _copy_marketplace_repo(tmp_path)
    hooks_dir = repo / "plugins" / "lakehouse-dev-ops" / "hooks"
    hooks_dir.mkdir(parents=True)
    (hooks_dir / "hooks.json").write_text("{}", encoding="utf-8")

    summary = validate_repository(repo)
    assert any("hooks/hooks.json" in issue.message for issue in summary.issues)
