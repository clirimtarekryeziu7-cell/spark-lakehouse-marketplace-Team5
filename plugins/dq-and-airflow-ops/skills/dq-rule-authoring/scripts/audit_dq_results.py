#!/usr/bin/env python3
"""Read-only audit of `dq_audit_results` rows exported as CSV.

Checks that the recorded rules are well formed and, with `--catalog`, that they
match the DQ rule table in the project's architecture document. It reads a file
or stdin, never connects to the lakehouse, and never writes files.
"""

from __future__ import annotations

import argparse
import csv
import io
import itertools
import json
import re
import sys
from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

REQUIRED_COLUMNS: tuple[str, ...] = (
    "run_id",
    "batch_date",
    "layer",
    "table_name",
    "check_name",
    "severity",
    "status",
    "failed_count",
    "total_count",
)
# Which statuses each severity may have. Anything else would not gate as intended.
ALLOWED_STATUSES: dict[str, frozenset[str]] = {
    "ERROR": frozenset({"PASS", "FAIL"}),
    "WARN": frozenset({"PASS", "WARN"}),
    "INFO": frozenset({"PASS"}),
}
MAX_EXAMPLES = 8

_SNAKE_CASE = re.compile(r"^[a-z][a-z0-9]*(?:_[a-z0-9]+)*$")
_CODE = re.compile(r"`([^`]+)`")
_PARENTHESES = re.compile(r"\([^()]*\)")
_PLACEHOLDER = re.compile(r"<[^<>]+>")
_SAME_AS = re.compile(r"same checks as `([^`]+)`", re.IGNORECASE)


class AuditInputError(ValueError):
    """The export or the catalog cannot be audited."""


@dataclass(frozen=True)
class CheckResult:
    """Structured result emitted by an individual audit check."""

    name: str
    status: str  # PASS, WARN, FAIL, SKIP
    summary: str
    details: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class CatalogRule:
    """One row of the documented rule table."""

    layer: str
    tables: tuple[str, ...]
    applies_to_all: bool  # the table cell is prose such as "all 10 tables"
    checks: tuple[str, ...]
    severity: str
    excluded: tuple[str, ...] = ()  # "all except `a`, `b`"
    same_as: str = ""  # "same checks as `table`": `tables` are other audit names of that table

    def covers(self, layer: str, table: str, check: str) -> bool:
        if layer != self.layer or not any(_matches(name, check) for name in self.checks):
            return False
        if self.applies_to_all:
            return not any(_matches(name, table) for name in self.excluded)
        return any(_matches(name, table) for name in self.tables)


def _matches(documented: str, actual: str) -> bool:
    """Compare names, letting a `<placeholder>` in the documented one stand for any text."""
    parts = [re.escape(part) for part in _PLACEHOLDER.split(documented)]
    return re.fullmatch(".+".join(parts), actual) is not None


# Lines to search for the CSV header. Anything before it, such as the progress bar DuckDB prints
# on stdout for a slow query, is not part of the export.
MAX_PREAMBLE_LINES = 50


def _skip_preamble(handle: Iterable[str], required: Sequence[str]) -> list[str]:
    """Start at the header line: the first line that names every required column."""
    lines = list(handle)
    for index, line in enumerate(lines[:MAX_PREAMBLE_LINES]):
        cells = {cell.strip().strip('"') for cell in line.strip().split(",")}
        if set(required) <= cells:
            if index:
                print(
                    f"Skipped {index} line(s) printed before the CSV header, such as a progress "
                    "bar; line numbers below count from the header.",
                    file=sys.stderr,
                )
            return lines[index:]
    # No header found: start at the first non-blank line, so the usual error names what is missing.
    return list(itertools.dropwhile(lambda line: not line.strip(), lines))


def read_rows(handle: Iterable[str]) -> list[dict[str, str]]:
    """Read exported audit rows and verify the columns are there."""
    reader = csv.DictReader(_skip_preamble(handle, REQUIRED_COLUMNS))
    if not reader.fieldnames:
        raise AuditInputError(
            "the input is empty; the table is probably not built yet, or the export failed"
        )
    missing = [name for name in REQUIRED_COLUMNS if name not in (reader.fieldnames or [])]
    if missing:
        raise AuditInputError(f"missing column(s): {', '.join(missing)}")
    rows = []
    for number, row in enumerate(reader, start=2):  # line 1 is the header
        # DictReader stores extra cells under None and fills missing ones with None.
        if None in row or None in row.values():
            raise AuditInputError(f"line {number} has the wrong number of columns")
        rows.append({name: row[name].strip() for name in REQUIRED_COLUMNS})
    if not rows:
        raise AuditInputError("the export has a header but no rows")
    return rows


def parse_catalog(markdown: str) -> list[CatalogRule]:
    """Read rules from the Markdown table with the columns Layer, Table, Check Name, Severity."""
    rules: list[CatalogRule] = []
    columns: dict[str, int] | None = None
    for line in markdown.splitlines():
        if not line.lstrip().startswith("|"):
            columns = None
            continue
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if columns is None:
            header = {cell.lower(): index for index, cell in enumerate(cells)}
            wanted = ("layer", "table", "check name", "severity")
            columns = header if all(name in header for name in wanted) else {}
            continue
        if not columns or len(cells) <= columns["severity"]:
            continue
        severity = cells[columns["severity"]].strip("`").upper()
        check_cell = cells[columns["check name"]]
        table_cell = cells[columns["table"]]
        layer = cells[columns["layer"]].lower()
        if same_as := _SAME_AS.search(check_cell):
            # e.g. `gold_employee_churn_features_wave_<n>`: another audit name, same rules.
            tables = tuple(_CODE.findall(table_cell))
            rules.append(CatalogRule(layer, tables, False, (), "", same_as=same_as[1]))
            continue
        # Examples in parentheses, e.g. the inputs of `input_not_empty_<input>`, are not names.
        checks = tuple(_CODE.findall(_PARENTHESES.sub("", check_cell)))
        if severity not in ALLOWED_STATUSES or not checks:
            continue  # separator, quarantine routing, or a TODO row
        _, _, after_except = table_cell.partition("except")
        rules.append(
            CatalogRule(
                layer=layer,
                tables=tuple(_CODE.findall(table_cell)),
                applies_to_all=re.match(r"all\b", table_cell, re.IGNORECASE) is not None,
                checks=checks,
                severity=severity,
                excluded=tuple(_CODE.findall(after_except)),
            )
        )
    if not rules:
        raise AuditInputError("no DQ rule table found in the catalog document")
    return rules


def _result(
    name: str, offenders: Iterable[str], ok: str, bad: str, *, severity: str = "FAIL"
) -> CheckResult:
    found = sorted(set(offenders))
    if not found:
        return CheckResult(name, "PASS", ok)
    return CheckResult(
        name,
        severity,
        f"{len(found)} {bad}",
        {"count": len(found), "examples": found[:MAX_EXAMPLES]},
    )


def _label(row: dict[str, str]) -> str:
    return f"{row['table_name']}.{row['check_name']}"


def _check_rows(rows: Sequence[dict[str, str]]) -> list[CheckResult]:
    """Check each audit row on its own."""
    bad_names: list[str] = []
    bad_severity: list[str] = []
    bad_status: list[str] = []
    bad_counts: list[str] = []
    for row in rows:
        label, severity, status = _label(row), row["severity"], row["status"]
        if not _SNAKE_CASE.match(row["check_name"]):
            bad_names.append(label)
        if severity not in ALLOWED_STATUSES:
            bad_severity.append(f"{label}: severity {severity or 'NULL'}")
        elif status not in ALLOWED_STATUSES[severity]:
            bad_status.append(f"{label}: {severity} with status {status or 'NULL'}")
        try:
            failed, total = int(row["failed_count"]), int(row["total_count"])
        except ValueError:
            bad_counts.append(f"{label}: counts are not whole numbers")
            continue
        if failed < 0 or total < 0:
            bad_counts.append(f"{label}: negative count")
        elif failed == 0 and status in ("WARN", "FAIL"):
            bad_counts.append(f"{label}: {status} with failed_count 0")
    return [
        _result(
            "check_names_snake_case",
            bad_names,
            "Every check name is lower snake_case.",
            "check name(s) are not lower snake_case.",
        ),
        _result(
            "known_severity",
            bad_severity,
            "Every severity is ERROR, WARN or INFO.",
            "rule(s) use an unknown severity, so a failure would not block the pipeline.",
        ),
        _result(
            "status_matches_severity",
            bad_status,
            "Every status is one its severity allows.",
            "rule(s) have a status their severity does not allow.",
        ),
        _result(
            "counts_explain_status",
            bad_counts,
            "Counts are valid, and every WARN or FAIL has failed rows.",
            "rule(s) have counts that do not explain their status.",
        ),
    ]


def _check_history(rows: Sequence[dict[str, str]]) -> list[CheckResult]:
    """Check rows against each other."""
    per_key = Counter((r["batch_date"], r["layer"], r["table_name"], r["check_name"]) for r in rows)
    runs: dict[tuple[str, str, str], set[str]] = defaultdict(set)
    severities: dict[str, set[str]] = defaultdict(set)
    largest_total: dict[str, int] = defaultdict(int)
    for row in rows:
        runs[row["batch_date"], row["layer"], row["table_name"]].add(row["run_id"])
        severities[_label(row)].add(row["severity"])
        if row["severity"] == "ERROR" and row["total_count"].isdigit():
            largest_total[_label(row)] = max(largest_total[_label(row)], int(row["total_count"]))
    return [
        _result(
            "one_row_per_check",
            (f"{t}.{c} on {d}: {n} rows" for (d, _, t, c), n in per_key.items() if n > 1),
            "One row per batch date, table and check name.",
            "check(s) recorded more than once for a batch date; two rules may share a name.",
        ),
        _result(
            "one_run_per_table_and_date",
            (f"{t} on {d}: {len(ids)} run_ids" for (d, _, t), ids in runs.items() if len(ids) > 1),
            "Each table and batch date has results from one run.",
            "table(s) mix results of several runs; something bypasses the shared audit writer.",
        ),
        _result(
            "stable_severity",
            (f"{name}: {', '.join(sorted(s))}" for name, s in severities.items() if len(s) > 1),
            "Every rule keeps the same severity over time.",
            "rule(s) changed severity between batch dates.",
            severity="WARN",
        ),
        _result(
            "hard_rules_saw_rows",
            (name for name, total in largest_total.items() if total == 0),
            "Every ERROR rule was evaluated on rows at least once.",
            "ERROR rule(s) only ever ran on 0 rows, so they have proved nothing yet.",
            severity="WARN",
        ),
    ]


def _check_catalog(
    rows: Sequence[dict[str, str]], rules: Sequence[CatalogRule] | None
) -> list[CheckResult]:
    names = ("recorded_rules_documented", "severity_matches_catalog", "documented_rules_recorded")
    if rules is None:
        return [CheckResult(name, "SKIP", "No --catalog given.") for name in names]

    # Every severity a rule was recorded with, so the result does not depend on row order.
    recorded: dict[tuple[str, str, str], set[str]] = defaultdict(set)
    for row in rows:
        recorded[row["layer"], row["table_name"], row["check_name"]].add(row["severity"])
    aliases = [rule for rule in rules if rule.same_as]
    checked = [rule for rule in rules if not rule.same_as]
    undocumented: list[str] = []
    mismatched: list[str] = []
    for (layer, table, check), severities in recorded.items():
        tables = {table} | {
            alias.same_as
            for alias in aliases
            if alias.layer == layer and any(_matches(name, table) for name in alias.tables)
        }
        documented = {
            rule.severity for rule in checked for name in tables if rule.covers(layer, name, check)
        }
        if not documented:
            undocumented.append(f"{layer}: {table}.{check}")
            continue
        wanted = "/".join(sorted(documented))
        mismatched += [
            f"{table}.{check}: recorded {severity}, documented {wanted}"
            for severity in sorted(severities - documented)
        ]

    # Only tables with at least one result: the others were simply not built for this export.
    seen_tables = {(layer, table) for layer, table, _ in recorded}
    unrecorded = [
        f"{rule.layer}: {table}.{check}"
        for rule in checked
        if not rule.applies_to_all
        for table in rule.tables
        if (rule.layer, table) in seen_tables
        for check in rule.checks
        if not any(
            layer == rule.layer and name == table and _matches(check, actual)
            for layer, name, actual in recorded
        )
    ]
    return [
        _result(
            names[0],
            undocumented,
            "Every recorded rule is in the catalog.",
            "recorded rule(s) are missing from the catalog.",
            severity="WARN",
        ),
        _result(
            names[1],
            mismatched,
            "Recorded and documented severities agree.",
            "rule(s) run with another severity than the catalog says.",
        ),
        _result(
            names[2],
            unrecorded,
            "Every documented rule of the exported tables has a result.",
            "documented rule(s) have no result: not implemented, not wired, or overwritten.",
            severity="WARN",
        ),
    ]


def _check_required(rows: Sequence[dict[str, str]], required: Sequence[str]) -> CheckResult:
    if not required:
        return CheckResult("required_rules_recorded", "SKIP", "No --require given.")
    recorded = {_label(row) for row in rows}
    return _result(
        "required_rules_recorded",
        (name for name in required if name not in recorded),
        f"All {len(required)} required rule(s) have a result.",
        "required rule(s) have no result.",
    )


def audit(
    rows: Sequence[dict[str, str]],
    *,
    rules: Sequence[CatalogRule] | None = None,
    required: Sequence[str] = (),
) -> list[CheckResult]:
    """Run every check on exported audit rows."""
    return [
        *_check_rows(rows),
        *_check_history(rows),
        *_check_catalog(rows, rules),
        _check_required(rows, required),
    ]


def build_parser() -> argparse.ArgumentParser:
    """Create the CLI argument parser."""
    parser = argparse.ArgumentParser(
        description="Audit exported dq_audit_results rows (read-only)."
    )
    parser.add_argument("--csv", default="-", help="CSV export to read, or `-` for stdin.")
    parser.add_argument(
        "--catalog",
        type=Path,
        help="Markdown file with the documented rule table, e.g. docs/architecture.md.",
    )
    parser.add_argument(
        "--require",
        action="append",
        default=[],
        metavar="TABLE.CHECK",
        help="Fail unless this rule has a result. Repeat for several rules.",
    )
    parser.add_argument("--json", action="store_true", help="Print JSON instead of plain text.")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint: 0 = no FAIL, 1 = at least one FAIL, 2 = input not auditable."""
    args = build_parser().parse_args(argv)
    try:
        raw = sys.stdin.buffer.read() if args.csv == "-" else Path(args.csv).read_bytes()
        # utf-8-sig: PowerShell may prepend a BOM when piping or redirecting.
        rows = read_rows(io.StringIO(raw.decode("utf-8-sig"), newline=""))
        rules = parse_catalog(args.catalog.read_text("utf-8-sig")) if args.catalog else None
    except (AuditInputError, OSError, UnicodeDecodeError, csv.Error) as exc:
        print(f"Cannot audit the DQ results: {exc}", file=sys.stderr)
        return 2

    results = audit(rows, rules=rules, required=args.require)
    if args.json:
        payload = {"rows": len(rows), "results": [asdict(item) for item in results]}
        print(json.dumps(payload, indent=2))
    else:
        dates = sorted({row["batch_date"] for row in rows})
        print(f"DQ Results Audit ({len(rows)} rows, {dates[0]} to {dates[-1]})")
        for item in results:
            print(f"[{item.status}] {item.name}: {item.summary}")
            for example in item.details.get("examples", []):
                print(f"       - {example}")
            hidden = item.details.get("count", 0) - len(item.details.get("examples", []))
            if hidden > 0:
                print(f"       - ... and {hidden} more")
    return 1 if any(item.status == "FAIL" for item in results) else 0


if __name__ == "__main__":
    raise SystemExit(main())
