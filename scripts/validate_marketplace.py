#!/usr/bin/env python3
"""Cross-harness validator for the `spark-lakehouse-marketplace` repository.

Validates:
- Agent Plugins 1.0 `plugin.json` manifests (closed schema, naming, semver)
- `SKILL.md` YAML frontmatter (`name`, `description`) and relative asset links
- Plain Markdown `rules/AGENTS.md` (no frontmatter, <= 24,000 bytes)
- Root `hooks.json` placement (rejects misplaced `hooks/hooks.json`)
- Strict synchronization across `.github/plugin/marketplace.json`,
  `.claude-plugin/marketplace.json`, `.cursor-plugin/marketplace.json`,
  `.agents/plugins/marketplace.json`, and `.agents/plugins.json`
- Reusable plugin and skill templates under `templates/`
"""

from __future__ import annotations

import argparse
import json
import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

AGENT_PLUGINS_SCHEMA = "https://agent-plugins.org/schemas/1.0.0/plugin.schema.json"

ALLOWED_PLUGIN_KEYS: frozenset[str] = frozenset(
    {
        "$schema",
        "name",
        "version",
        "description",
        "author",
        "homepage",
        "repository",
        "license",
        "keywords",
        "extensions",
    }
)

ALLOWED_CURSOR_ENTRY_KEYS: frozenset[str] = frozenset({"name", "source", "description"})

MAX_RULES_BYTES = 24_000
MAX_SKILL_NAME_LEN = 64

_KEBAB_CASE_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_SEMVER_RE = re.compile(r"^\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?$")
_MARKDOWN_LINK_RE = re.compile(r"\[[^\]]+\]\(([^)\s]+)\)")
_RELATIVE_ASSET_PREFIXES = (
    "./scripts/",
    "./references/",
    "./examples/",
    "./resources/",
    "scripts/",
    "references/",
    "examples/",
    "resources/",
)


@dataclass(frozen=True)
class ValidationIssue:
    """Single validation error or warning tied to a repository path."""

    severity: str  # ERROR or WARN
    path: str
    message: str


@dataclass(frozen=True)
class ValidationSummary:
    """Aggregated validation results and inventory counts."""

    issues: list[ValidationIssue]
    plugin_count: int
    skill_count: int
    catalog_count: int


def _rel_path(path: Path, root: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return path.as_posix()


def strip_jsonc(text: str) -> str:
    """Strip `//`, `/* ... */` comments and trailing commas from JSONC text."""
    out: list[str] = []
    i = 0
    n = len(text)
    in_string = False
    escaped = False

    while i < n:
        ch = text[i]
        if in_string:
            out.append(ch)
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
            i += 1
            continue

        if ch == '"':
            in_string = True
            out.append(ch)
            i += 1
            continue

        if ch == "/" and i + 1 < n and text[i + 1] == "/":
            i += 2
            while i < n and text[i] not in ("\n", "\r"):
                i += 1
            continue

        if ch == "/" and i + 1 < n and text[i + 1] == "*":
            i += 2
            while i + 1 < n and not (text[i] == "*" and text[i + 1] == "/"):
                i += 1
            i += 2
            continue

        out.append(ch)
        i += 1

    without_comments = "".join(out)
    # Remove trailing commas before closing `}` or `]` outside strings
    cleaned: list[str] = []
    i = 0
    m = len(without_comments)
    in_string = False
    escaped = False
    while i < m:
        ch = without_comments[i]
        if in_string:
            cleaned.append(ch)
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
            i += 1
            continue
        if ch == '"':
            in_string = True
            cleaned.append(ch)
            i += 1
            continue
        if ch == ",":
            j = i + 1
            while j < m and without_comments[j] in " \t\r\n":
                j += 1
            if j < m and without_comments[j] in ("}", "]"):
                i += 1
                continue
        cleaned.append(ch)
        i += 1

    return "".join(cleaned)


def parse_strict_json(path: Path) -> Any:
    """Parse strict JSON from `path`."""
    return json.loads(path.read_text(encoding="utf-8-sig"))


def parse_jsonc_file(path: Path) -> Any:
    """Parse JSONC (with comments/trailing commas) from `path`."""
    return json.loads(strip_jsonc(path.read_text(encoding="utf-8-sig")))


def _unquote_yaml_scalar(value: str) -> str:
    stripped = value.strip()
    if len(stripped) >= 2 and stripped[0] == stripped[-1] and stripped[0] in ('"', "'"):
        return stripped[1:-1]
    return stripped


def parse_skill_frontmatter(markdown_text: str) -> tuple[dict[str, str], str]:
    """Parse YAML frontmatter (`--- ... ---`) and return `(fields, body)`."""
    normalized = markdown_text.lstrip("\ufeff").replace("\r\n", "\n")
    lines = normalized.split("\n")
    if not lines or lines[0].strip() != "---":
        raise ValueError("SKILL.md must begin with a YAML frontmatter block (`---`).")

    end_idx: int | None = None
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            end_idx = idx
            break

    if end_idx is None:
        raise ValueError("SKILL.md frontmatter is missing a closing `---` delimiter.")

    fm_lines = lines[1:end_idx]
    body = "\n".join(lines[end_idx + 1 :])

    fields: dict[str, str] = {}
    i = 0
    while i < len(fm_lines):
        raw = fm_lines[i]
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            i += 1
            continue
        if ":" not in raw:
            raise ValueError(f"Malformed frontmatter line: {raw!r}")
        key, raw_val = raw.split(":", 1)
        key = key.strip()
        val = raw_val.strip()

        if val in (">", ">-", "|", "|-"):
            fold = val.startswith(">")
            block_lines: list[str] = []
            i += 1
            while i < len(fm_lines):
                next_line = fm_lines[i]
                if next_line.strip() == "":
                    block_lines.append("")
                    i += 1
                    continue
                if next_line[0].isspace():
                    block_lines.append(next_line.strip())
                    i += 1
                    continue
                break
            if fold:
                fields[key] = " ".join(part for part in block_lines if part).strip()
            else:
                fields[key] = "\n".join(block_lines).strip()
            continue

        fields[key] = _unquote_yaml_scalar(val)
        i += 1

    return fields, body


def validate_skill(
    skill_dir: Path,
    repo_root: Path,
    *,
    require_dir_match: bool = True,
) -> tuple[str | None, list[ValidationIssue]]:
    """Validate a single skill folder (`SKILL.md` frontmatter and relative links)."""
    issues: list[ValidationIssue] = []
    skill_md = skill_dir / "SKILL.md"
    rel_skill = _rel_path(skill_md, repo_root)

    if not skill_md.is_file():
        issues.append(
            ValidationIssue("ERROR", _rel_path(skill_dir, repo_root), "Missing SKILL.md.")
        )
        return None, issues

    try:
        fields, body = parse_skill_frontmatter(skill_md.read_text(encoding="utf-8"))
    except ValueError as exc:
        issues.append(ValidationIssue("ERROR", rel_skill, str(exc)))
        return None, issues

    skill_name = fields.get("name", "")
    if not skill_name:
        issues.append(ValidationIssue("ERROR", rel_skill, "Frontmatter missing `name`."))
    else:
        if len(skill_name) > MAX_SKILL_NAME_LEN or not _KEBAB_CASE_RE.match(skill_name):
            issues.append(
                ValidationIssue(
                    "ERROR",
                    rel_skill,
                    f"Skill `name` {skill_name!r} must be lowercase kebab-case (<= 64 chars).",
                )
            )
        if require_dir_match and skill_name != skill_dir.name:
            issues.append(
                ValidationIssue(
                    "ERROR",
                    rel_skill,
                    f"Skill `name` {skill_name!r} must match directory name {skill_dir.name!r}.",
                )
            )

    description = fields.get("description", "").strip()
    if not description:
        issues.append(ValidationIssue("ERROR", rel_skill, "Frontmatter missing `description`."))

    resolved_skill_root = skill_dir.resolve()
    for target in _MARKDOWN_LINK_RE.findall(body):
        if not target.startswith(_RELATIVE_ASSET_PREFIXES):
            continue
        clean_target = target.split("#", 1)[0]
        resolved_target = (skill_dir / clean_target).resolve()
        if not resolved_target.is_relative_to(resolved_skill_root):
            issues.append(
                ValidationIssue(
                    "ERROR",
                    rel_skill,
                    f"Relative skill link escapes skill directory: {target!r}.",
                )
            )
            continue
        if not resolved_target.exists():
            issues.append(
                ValidationIssue(
                    "ERROR",
                    rel_skill,
                    f"Broken relative skill link target does not exist: {target!r}.",
                )
            )

    return (skill_name or None), issues


def validate_plugin(
    plugin_dir: Path,
    repo_root: Path,
    *,
    require_dir_match: bool = True,
) -> tuple[dict[str, Any] | None, list[str], list[ValidationIssue]]:
    """Validate a plugin directory against Agent Plugins 1.0 and skill/rule rules."""
    issues: list[ValidationIssue] = []
    manifest_path = plugin_dir / "plugin.json"
    rel_manifest = _rel_path(manifest_path, repo_root)

    if not manifest_path.is_file():
        issues.append(
            ValidationIssue("ERROR", _rel_path(plugin_dir, repo_root), "Missing plugin.json.")
        )
        return None, [], issues

    try:
        manifest = parse_strict_json(manifest_path)
    except (json.JSONDecodeError, OSError) as exc:
        issues.append(ValidationIssue("ERROR", rel_manifest, f"Invalid JSON: {exc}"))
        return None, [], issues

    if not isinstance(manifest, dict):
        issues.append(ValidationIssue("ERROR", rel_manifest, "plugin.json must be a JSON object."))
        return None, [], issues

    unknown_keys = sorted(set(manifest.keys()) - ALLOWED_PLUGIN_KEYS)
    if unknown_keys:
        issues.append(
            ValidationIssue(
                "ERROR",
                rel_manifest,
                "Disallowed top-level plugin.json field(s) for Agent Plugins 1.0: "
                f"{', '.join(unknown_keys)}.",
            )
        )

    if manifest.get("$schema") != AGENT_PLUGINS_SCHEMA:
        issues.append(
            ValidationIssue(
                "ERROR",
                rel_manifest,
                f"$schema must equal {AGENT_PLUGINS_SCHEMA!r}.",
            )
        )

    plugin_name = manifest.get("name")
    if not isinstance(plugin_name, str) or not _KEBAB_CASE_RE.match(plugin_name):
        issues.append(
            ValidationIssue(
                "ERROR",
                rel_manifest,
                f"Plugin `name` {plugin_name!r} must be a lowercase kebab-case string.",
            )
        )
    elif require_dir_match and plugin_name != plugin_dir.name:
        issues.append(
            ValidationIssue(
                "ERROR",
                rel_manifest,
                f"Plugin `name` {plugin_name!r} must match directory name {plugin_dir.name!r}.",
            )
        )

    version = manifest.get("version")
    if not isinstance(version, str) or not _SEMVER_RE.match(version):
        issues.append(
            ValidationIssue(
                "ERROR",
                rel_manifest,
                f"Plugin `version` {version!r} must be a valid semver string.",
            )
        )

    description = manifest.get("description")
    if not isinstance(description, str) or not description.strip():
        issues.append(
            ValidationIssue("ERROR", rel_manifest, "Plugin `description` must be non-empty.")
        )

    author = manifest.get("author")
    if author is not None:
        if (
            not isinstance(author, dict)
            or not isinstance(author.get("name"), str)
            or not author["name"].strip()
        ):
            issues.append(
                ValidationIssue(
                    "ERROR",
                    rel_manifest,
                    "Plugin `author` must be an object with a non-empty `name` string.",
                )
            )
        elif "url" in author and (
            not isinstance(author["url"], str) or not author["url"].startswith("https://")
        ):
            issues.append(
                ValidationIssue(
                    "ERROR",
                    rel_manifest,
                    "Plugin `author.url` must start with `https://`.",
                )
            )

    for url_field in ("homepage", "repository"):
        val = manifest.get(url_field)
        if val is not None and (not isinstance(val, str) or not val.startswith("https://")):
            issues.append(
                ValidationIssue(
                    "ERROR",
                    rel_manifest,
                    f"Plugin `{url_field}` must be an `https://` URL string.",
                )
            )

    keywords = manifest.get("keywords")
    if keywords is not None and (
        not isinstance(keywords, list)
        or not all(isinstance(k, str) and k.strip() for k in keywords)
    ):
        issues.append(
            ValidationIssue(
                "ERROR",
                rel_manifest,
                "Plugin `keywords` must be an array of non-empty strings.",
            )
        )

    # Check hooks placement rule
    misplaced_hooks = plugin_dir / "hooks" / "hooks.json"
    root_hooks = plugin_dir / "hooks.json"
    if misplaced_hooks.is_file() and not root_hooks.is_file():
        issues.append(
            ValidationIssue(
                "ERROR",
                _rel_path(misplaced_hooks, repo_root),
                "hooks.json must sit at the plugin root, not under hooks/hooks.json.",
            )
        )

    # Check rules/AGENTS.md if present
    rules_file = plugin_dir / "rules" / "AGENTS.md"
    if rules_file.is_file():
        raw_bytes = rules_file.read_bytes()
        rel_rules = _rel_path(rules_file, repo_root)
        if len(raw_bytes) > MAX_RULES_BYTES:
            issues.append(
                ValidationIssue(
                    "ERROR",
                    rel_rules,
                    f"rules/AGENTS.md exceeds {MAX_RULES_BYTES} bytes ({len(raw_bytes)} bytes).",
                )
            )
        text = raw_bytes.decode("utf-8-sig").lstrip()
        if text.startswith("---"):
            issues.append(
                ValidationIssue(
                    "ERROR",
                    rel_rules,
                    "rules/AGENTS.md must be plain Markdown without YAML frontmatter (`---`).",
                )
            )

    # Validate bundled skills
    skill_dirs_found: list[str] = []
    seen_skill_names: set[str] = set()
    skills_root = plugin_dir / "skills"
    if skills_root.is_dir():
        for entry in sorted(skills_root.iterdir()):
            if not entry.is_dir():
                continue
            skill_name, skill_issues = validate_skill(entry, repo_root, require_dir_match=True)
            issues.extend(skill_issues)
            skill_dirs_found.append(entry.name)
            if skill_name:
                if skill_name in seen_skill_names:
                    issues.append(
                        ValidationIssue(
                            "ERROR",
                            _rel_path(entry, repo_root),
                            f"Duplicate skill name {skill_name!r} inside plugin.",
                        )
                    )
                seen_skill_names.add(skill_name)

    return manifest, skill_dirs_found, issues


def _resolve_relative_source(repo_root: Path, source_str: str) -> Path:
    return (repo_root / source_str).resolve()


def validate_catalogs(
    repo_root: Path,
    plugins_meta: dict[str, tuple[dict[str, Any], list[str]]],
) -> tuple[int, list[ValidationIssue]]:
    """Validate all 5 root marketplace and registration manifests against `plugins/`."""
    issues: list[ValidationIssue] = []
    catalogs_checked = 0
    expected_names = set(plugins_meta.keys())

    # 1. .github/plugin/marketplace.json (Copilot CLI & VS Code)
    gh_path = repo_root / ".github" / "plugin" / "marketplace.json"
    rel_gh = _rel_path(gh_path, repo_root)
    if not gh_path.is_file():
        issues.append(ValidationIssue("ERROR", rel_gh, "Missing Copilot marketplace.json."))
    else:
        catalogs_checked += 1
        try:
            gh = parse_strict_json(gh_path)
            if not isinstance(gh, dict) or not isinstance(gh.get("plugins"), list):
                issues.append(
                    ValidationIssue("ERROR", rel_gh, "Copilot marketplace must define `plugins`.")
                )
            else:
                seen: set[str] = set()
                for entry in gh["plugins"]:
                    if not isinstance(entry, dict):
                        issues.append(
                            ValidationIssue("ERROR", rel_gh, "Plugin entry must be an object.")
                        )
                        continue
                    name = entry.get("name")
                    source = entry.get("source")
                    if not isinstance(name, str) or name not in plugins_meta:
                        issues.append(
                            ValidationIssue(
                                "ERROR",
                                rel_gh,
                                f"Unknown plugin {name!r} in Copilot marketplace.",
                            )
                        )
                        continue
                    seen.add(name)
                    manifest, _ = plugins_meta[name]
                    expected_source = f"./plugins/{name}"
                    if source != expected_source:
                        issues.append(
                            ValidationIssue(
                                "ERROR",
                                rel_gh,
                                f"Plugin {name!r} source must be {expected_source!r}, "
                                f"got {source!r}.",
                            )
                        )
                    elif not _resolve_relative_source(repo_root, source).is_dir():
                        issues.append(
                            ValidationIssue("ERROR", rel_gh, f"Source dir missing: {source!r}.")
                        )
                    if entry.get("version") != manifest.get("version"):
                        issues.append(
                            ValidationIssue(
                                "ERROR",
                                rel_gh,
                                f"Plugin {name!r} version out of sync with plugin.json.",
                            )
                        )
                    if entry.get("description") != manifest.get("description"):
                        issues.append(
                            ValidationIssue(
                                "ERROR",
                                rel_gh,
                                f"Plugin {name!r} description out of sync with plugin.json.",
                            )
                        )
                if seen != expected_names:
                    missing = sorted(expected_names - seen)
                    issues.append(
                        ValidationIssue(
                            "ERROR",
                            rel_gh,
                            f"Copilot marketplace missing plugin(s): {', '.join(missing)}.",
                        )
                    )
        except (json.JSONDecodeError, OSError) as exc:
            issues.append(ValidationIssue("ERROR", rel_gh, f"Invalid JSON: {exc}"))

    # 2. .claude-plugin/marketplace.json (Claude Code)
    claude_path = repo_root / ".claude-plugin" / "marketplace.json"
    rel_claude = _rel_path(claude_path, repo_root)
    if not claude_path.is_file():
        issues.append(ValidationIssue("ERROR", rel_claude, "Missing Claude Code marketplace.json."))
    else:
        catalogs_checked += 1
        try:
            claude = parse_strict_json(claude_path)
            if not isinstance(claude, dict) or not isinstance(claude.get("plugins"), list):
                issues.append(
                    ValidationIssue(
                        "ERROR", rel_claude, "Claude marketplace must define `plugins`."
                    )
                )
            else:
                seen = set()
                for entry in claude["plugins"]:
                    if not isinstance(entry, dict):
                        issues.append(
                            ValidationIssue("ERROR", rel_claude, "Plugin entry must be an object.")
                        )
                        continue
                    name = entry.get("name")
                    if not isinstance(name, str) or name not in plugins_meta:
                        issues.append(
                            ValidationIssue(
                                "ERROR",
                                rel_claude,
                                f"Unknown plugin {name!r} in Claude marketplace.",
                            )
                        )
                        continue
                    seen.add(name)
                    manifest, skill_dirs = plugins_meta[name]
                    expected_source = f"./plugins/{name}"
                    if entry.get("source") != expected_source:
                        issues.append(
                            ValidationIssue(
                                "ERROR",
                                rel_claude,
                                f"Plugin {name!r} source must be {expected_source!r}.",
                            )
                        )
                    if entry.get("strict") is not False:
                        issues.append(
                            ValidationIssue(
                                "ERROR",
                                rel_claude,
                                f"Plugin {name!r} should set `strict: false` for explicit skills.",
                            )
                        )
                    if entry.get("version") != manifest.get("version"):
                        issues.append(
                            ValidationIssue(
                                "ERROR",
                                rel_claude,
                                f"Plugin {name!r} version out of sync with plugin.json.",
                            )
                        )
                    skills_field = entry.get("skills")
                    expected_skills = [f"./skills/{s}" for s in sorted(skill_dirs)]
                    if (
                        not isinstance(skills_field, list)
                        or sorted(skills_field) != expected_skills
                    ):
                        issues.append(
                            ValidationIssue(
                                "ERROR",
                                rel_claude,
                                f"Plugin {name!r} skills mismatch: expected {expected_skills}, "
                                f"got {skills_field!r}.",
                            )
                        )
                    else:
                        plugin_root = repo_root / "plugins" / name
                        for skill_rel in skills_field:
                            if not (plugin_root / skill_rel / "SKILL.md").is_file():
                                issues.append(
                                    ValidationIssue(
                                        "ERROR",
                                        rel_claude,
                                        f"Missing SKILL.md for {name!r} skill {skill_rel!r}.",
                                    )
                                )
                if seen != expected_names:
                    missing = sorted(expected_names - seen)
                    issues.append(
                        ValidationIssue(
                            "ERROR",
                            rel_claude,
                            f"Claude marketplace missing plugin(s): {', '.join(missing)}.",
                        )
                    )
        except (json.JSONDecodeError, OSError) as exc:
            issues.append(ValidationIssue("ERROR", rel_claude, f"Invalid JSON: {exc}"))

    # 3. .cursor-plugin/marketplace.json (Cursor)
    cursor_path = repo_root / ".cursor-plugin" / "marketplace.json"
    rel_cursor = _rel_path(cursor_path, repo_root)
    if not cursor_path.is_file():
        issues.append(ValidationIssue("ERROR", rel_cursor, "Missing Cursor marketplace.json."))
    else:
        catalogs_checked += 1
        try:
            cursor = parse_strict_json(cursor_path)
            if not isinstance(cursor, dict) or not isinstance(cursor.get("plugins"), list):
                issues.append(
                    ValidationIssue(
                        "ERROR", rel_cursor, "Cursor marketplace must define `plugins`."
                    )
                )
            else:
                seen = set()
                for entry in cursor["plugins"]:
                    if not isinstance(entry, dict):
                        issues.append(
                            ValidationIssue("ERROR", rel_cursor, "Plugin entry must be an object.")
                        )
                        continue
                    extra_keys = sorted(set(entry.keys()) - ALLOWED_CURSOR_ENTRY_KEYS)
                    if extra_keys:
                        issues.append(
                            ValidationIssue(
                                "ERROR",
                                rel_cursor,
                                "Disallowed Cursor marketplace entry key(s): "
                                f"{', '.join(extra_keys)}.",
                            )
                        )
                    name = entry.get("name")
                    if not isinstance(name, str) or name not in plugins_meta:
                        issues.append(
                            ValidationIssue(
                                "ERROR",
                                rel_cursor,
                                f"Unknown plugin {name!r} in Cursor marketplace.",
                            )
                        )
                        continue
                    seen.add(name)
                    expected_source = f"./plugins/{name}"
                    if entry.get("source") != expected_source:
                        issues.append(
                            ValidationIssue(
                                "ERROR",
                                rel_cursor,
                                f"Plugin {name!r} source must be {expected_source!r}.",
                            )
                        )
                    manifest, _ = plugins_meta[name]
                    if entry.get("description") != manifest.get("description"):
                        issues.append(
                            ValidationIssue(
                                "ERROR",
                                rel_cursor,
                                f"Plugin {name!r} description out of sync with plugin.json.",
                            )
                        )
                if seen != expected_names:
                    missing = sorted(expected_names - seen)
                    issues.append(
                        ValidationIssue(
                            "ERROR",
                            rel_cursor,
                            f"Cursor marketplace missing plugin(s): {', '.join(missing)}.",
                        )
                    )
        except (json.JSONDecodeError, OSError) as exc:
            issues.append(ValidationIssue("ERROR", rel_cursor, f"Invalid JSON: {exc}"))

    # 4. .agents/plugins/marketplace.json (OpenAI Codex)
    codex_path = repo_root / ".agents" / "plugins" / "marketplace.json"
    rel_codex = _rel_path(codex_path, repo_root)
    if not codex_path.is_file():
        issues.append(ValidationIssue("ERROR", rel_codex, "Missing Codex marketplace.json."))
    else:
        catalogs_checked += 1
        try:
            codex = parse_strict_json(codex_path)
            if not isinstance(codex, dict) or not isinstance(codex.get("plugins"), list):
                issues.append(
                    ValidationIssue("ERROR", rel_codex, "Codex marketplace must define `plugins`.")
                )
            else:
                seen = set()
                for entry in codex["plugins"]:
                    if not isinstance(entry, dict):
                        issues.append(
                            ValidationIssue("ERROR", rel_codex, "Plugin entry must be an object.")
                        )
                        continue
                    name = entry.get("name")
                    if not isinstance(name, str) or name not in plugins_meta:
                        issues.append(
                            ValidationIssue(
                                "ERROR",
                                rel_codex,
                                f"Unknown plugin {name!r} in Codex marketplace.",
                            )
                        )
                        continue
                    seen.add(name)
                    source_obj = entry.get("source")
                    expected_path = f"./plugins/{name}"
                    if (
                        not isinstance(source_obj, dict)
                        or source_obj.get("source") != "local"
                        or source_obj.get("path") != expected_path
                    ):
                        issues.append(
                            ValidationIssue(
                                "ERROR",
                                rel_codex,
                                f"Plugin {name!r} source must be local path {expected_path!r}.",
                            )
                        )
                    policy = entry.get("policy")
                    if not isinstance(policy, dict) or not policy.get("installation"):
                        issues.append(
                            ValidationIssue(
                                "ERROR",
                                rel_codex,
                                f"Plugin {name!r} must define policy.installation.",
                            )
                        )
                if seen != expected_names:
                    missing = sorted(expected_names - seen)
                    issues.append(
                        ValidationIssue(
                            "ERROR",
                            rel_codex,
                            f"Codex marketplace missing plugin(s): {', '.join(missing)}.",
                        )
                    )
        except (json.JSONDecodeError, OSError) as exc:
            issues.append(ValidationIssue("ERROR", rel_codex, f"Invalid JSON: {exc}"))

    # 5. .agents/plugins.json (Antigravity local discovery)
    agy_path = repo_root / ".agents" / "plugins.json"
    rel_agy = _rel_path(agy_path, repo_root)
    if not agy_path.is_file():
        issues.append(ValidationIssue("ERROR", rel_agy, "Missing .agents/plugins.json."))
    else:
        catalogs_checked += 1
        try:
            agy = parse_jsonc_file(agy_path)
            if not isinstance(agy, dict) or not isinstance(agy.get("entries"), list):
                issues.append(
                    ValidationIssue("ERROR", rel_agy, ".agents/plugins.json must define `entries`.")
                )
            else:
                for entry in agy["entries"]:
                    if not isinstance(entry, dict) or not isinstance(entry.get("path"), str):
                        issues.append(
                            ValidationIssue(
                                "ERROR", rel_agy, "Entry in .agents/plugins.json needs a `path`."
                            )
                        )
                        continue
                    target_dir = (repo_root / entry["path"]).resolve()
                    if not target_dir.is_dir():
                        issues.append(
                            ValidationIssue(
                                "ERROR",
                                rel_agy,
                                f"Configured plugins path does not exist: {entry['path']!r}.",
                            )
                        )
                        continue
                    include_only = entry.get("include_only", [])
                    if isinstance(include_only, list):
                        for item in include_only:
                            if not (target_dir / str(item) / "plugin.json").is_file():
                                issues.append(
                                    ValidationIssue(
                                        "ERROR",
                                        rel_agy,
                                        f"include_only plugin {item!r} not found under "
                                        f"{entry['path']!r}.",
                                    )
                                )
        except (json.JSONDecodeError, OSError) as exc:
            issues.append(ValidationIssue("ERROR", rel_agy, f"Invalid JSONC: {exc}"))

    return catalogs_checked, issues


def validate_repository(repo_root: Path) -> ValidationSummary:
    """Validate all plugins, skills, catalogs, and templates in `repo_root`."""
    issues: list[ValidationIssue] = []
    plugins_root = repo_root / "plugins"
    plugins_meta: dict[str, tuple[dict[str, Any], list[str]]] = {}
    seen_plugin_names: set[str] = set()
    total_skills = 0

    if not plugins_root.is_dir():
        issues.append(ValidationIssue("ERROR", "plugins", "Missing plugins/ directory."))
    else:
        for plugin_dir in sorted(plugins_root.iterdir()):
            if not plugin_dir.is_dir():
                continue
            manifest, skill_dirs, plugin_issues = validate_plugin(
                plugin_dir, repo_root, require_dir_match=True
            )
            issues.extend(plugin_issues)
            total_skills += len(skill_dirs)
            if manifest and isinstance(manifest.get("name"), str):
                name = manifest["name"]
                if name in seen_plugin_names:
                    issues.append(
                        ValidationIssue(
                            "ERROR",
                            _rel_path(plugin_dir, repo_root),
                            f"Duplicate plugin name {name!r}.",
                        )
                    )
                seen_plugin_names.add(name)
                plugins_meta[name] = (manifest, skill_dirs)

    catalogs_checked, catalog_issues = validate_catalogs(repo_root, plugins_meta)
    issues.extend(catalog_issues)

    # Validate templates
    plugin_template_dir = repo_root / "templates" / "plugin-template"
    if not plugin_template_dir.is_dir():
        issues.append(
            ValidationIssue(
                "ERROR", "templates/plugin-template", "Missing templates/plugin-template/."
            )
        )
    else:
        _, _, tmpl_issues = validate_plugin(plugin_template_dir, repo_root, require_dir_match=False)
        issues.extend(tmpl_issues)

    skill_template_dir = repo_root / "templates" / "skill-template"
    if not skill_template_dir.is_dir():
        issues.append(
            ValidationIssue(
                "ERROR", "templates/skill-template", "Missing templates/skill-template/."
            )
        )
    else:
        _, tmpl_skill_issues = validate_skill(skill_template_dir, repo_root, require_dir_match=True)
        issues.extend(tmpl_skill_issues)

    return ValidationSummary(
        issues=issues,
        plugin_count=len(plugins_meta),
        skill_count=total_skills,
        catalog_count=catalogs_checked,
    )


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint for marketplace validation."""
    parser = argparse.ArgumentParser(description="Validate spark-lakehouse-marketplace schemas.")
    parser.add_argument(
        "--repo-root",
        type=Path,
        default=Path(__file__).resolve().parent.parent,
        help="Path to the marketplace repository root.",
    )
    args = parser.parse_args(argv)

    repo_root = args.repo_root.resolve()
    summary = validate_repository(repo_root)
    errors = [issue for issue in summary.issues if issue.severity == "ERROR"]
    warnings = [issue for issue in summary.issues if issue.severity == "WARN"]

    for issue in summary.issues:
        print(f"[{issue.severity}] {issue.path}: {issue.message}")

    print(
        f"Validated {summary.plugin_count} plugin(s), {summary.skill_count} skill(s), "
        f"{summary.catalog_count} root catalog(s): {len(errors)} error(s), "
        f"{len(warnings)} warning(s)."
    )
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
