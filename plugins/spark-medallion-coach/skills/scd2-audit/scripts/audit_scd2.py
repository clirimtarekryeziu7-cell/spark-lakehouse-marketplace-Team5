#!/usr/bin/env python3
"""Read-only structural audit of an SCD Type 2 table exported as CSV.

Reads rows from a file or stdin, checks them against a declared interval
convention, and reports PASS / WARN / FAIL per check. It never connects to the
lakehouse and never writes files. Only key values and dates of offending rows
are printed, never tracked attribute values such as hourly rates.
"""

from __future__ import annotations

import argparse
import csv
import io
import itertools
import json
import sys
from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import asdict, dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Any

DEFAULT_TRACKED: tuple[str, ...] = (
    "department",
    "role",
    "hourly_rate_eur",
    "is_active",
    "termination_date",
    "churn_type",
)

MAX_EXAMPLES = 5
_NULL_TOKENS = frozenset({"", "null", "none", "nan", "nat"})
_TRUE_TOKENS = frozenset({"true", "t", "1"})
_FALSE_TOKENS = frozenset({"false", "f", "0"})


class AuditInputError(ValueError):
    """The export cannot be audited (no rows, or required columns missing)."""


@dataclass(frozen=True)
class CheckResult:
    """Structured result emitted by an individual audit check."""

    name: str
    status: str  # PASS, WARN, FAIL, SKIP
    summary: str
    details: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Convention:
    """Column names and interval semantics the table claims to follow."""

    key: str = "emp_id"
    valid_from: str = "valid_from"
    valid_to: str = "valid_to"
    current: str = "is_current"
    interval: str = "closed"  # closed: valid_to is the last valid day; half-open: first invalid day
    open_end: date | None = date(9999, 12, 31)  # None: current rows have a NULL valid_to
    tracked: tuple[str, ...] = DEFAULT_TRACKED


@dataclass(frozen=True)
class Version:
    """One parsed table row."""

    key: str
    start: date
    end: date  # date.max when the version is open-ended
    is_open: bool
    is_current: bool
    tracked: tuple[str | None, ...]


def _clean(value: str | None) -> str | None:
    text = (value or "").strip()
    return None if text.lower() in _NULL_TOKENS else text


def _parse_date(text: str) -> date:
    """Parse `YYYY-MM-DD`, also accepting a midnight time part added by an export tool."""
    day, _, time_part = text.replace("T", " ").partition(" ")
    if time_part.strip("0:.Z+"):
        raise ValueError(f"not a whole day: {text!r}")
    return date.fromisoformat(day)


def _parse_bool(text: str) -> bool:
    lowered = text.lower()
    if lowered in _TRUE_TOKENS:
        return True
    if lowered in _FALSE_TOKENS:
        return False
    raise ValueError(f"not a boolean: {text!r}")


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


def read_rows(handle: Iterable[str], convention: Convention) -> list[dict[str, str]]:
    """Read CSV rows and verify the columns the structural checks need."""
    required = (
        convention.key,
        convention.valid_from,
        convention.valid_to,
        convention.current,
    )
    reader = csv.DictReader(_skip_preamble(handle, required))
    columns = reader.fieldnames or []
    if not columns:
        raise AuditInputError(
            "the input is empty; the table is probably not built yet, or the export failed"
        )
    missing = [name for name in required if name not in columns]
    if missing:
        raise AuditInputError(f"missing required column(s): {', '.join(missing)}")
    rows = list(reader)
    if not rows:
        raise AuditInputError("the export has a header but no rows")
    return rows


def parse_versions(
    rows: Sequence[dict[str, str]], convention: Convention
) -> tuple[list[Version], list[str]]:
    """Return parsed versions plus a message for every row that cannot be parsed."""
    versions: list[Version] = []
    problems: list[str] = []
    for number, row in enumerate(rows, start=2):  # line 1 is the header
        key = _clean(row[convention.key])
        raw_start = _clean(row[convention.valid_from])
        raw_end = _clean(row[convention.valid_to])
        raw_current = _clean(row[convention.current])
        label = f"line {number} ({convention.key}={key})"
        # DictReader stores extra cells under None and fills missing ones with None.
        if None in row or None in row.values():
            problems.append(f"{label}: wrong number of columns")
            continue
        if key is None or raw_start is None or raw_current is None:
            problems.append(f"{label}: NULL key, {convention.valid_from} or {convention.current}")
            continue
        if raw_end is None and convention.open_end is not None:
            problems.append(f"{label}: NULL {convention.valid_to}, expected {convention.open_end}")
            continue
        try:
            start = _parse_date(raw_start)
            end = date.max if raw_end is None else _parse_date(raw_end)
            is_current = _parse_bool(raw_current)
        except ValueError as exc:
            problems.append(f"{label}: {exc}")
            continue
        is_open = raw_end is None or end == convention.open_end
        versions.append(
            Version(
                key=key,
                start=start,
                end=date.max if is_open else end,
                is_open=is_open,
                is_current=is_current,
                tracked=tuple(_clean(row.get(name)) for name in convention.tracked),
            )
        )
    return versions, problems


def _result(
    name: str, offenders: Sequence[str], ok: str, bad: str, *, severity: str = "FAIL"
) -> CheckResult:
    if not offenders:
        return CheckResult(name, "PASS", ok)
    return CheckResult(
        name,
        severity,
        f"{len(offenders)} {bad}",
        {"count": len(offenders), "examples": list(offenders[:MAX_EXAMPLES])},
    )


def _group_by_key(versions: Iterable[Version]) -> dict[str, list[Version]]:
    grouped: dict[str, list[Version]] = defaultdict(list)
    for version in versions:
        grouped[version.key].append(version)
    for history in grouped.values():
        history.sort(key=lambda item: (item.start, item.end))
    return dict(sorted(grouped.items()))


def _check_intervals(
    grouped: dict[str, list[Version]], convention: Convention, *, allow_gaps: bool
) -> list[CheckResult]:
    """Check each interval on its own, then against the employee's earlier ones."""
    closed = convention.interval == "closed"
    negative: list[str] = []
    overlaps: list[str] = []
    gaps: list[str] = []
    for key, history in grouped.items():
        covered_to: date | None = None  # latest end seen so far, so nested intervals are caught
        for item in history:
            if item.end < item.start or (not closed and item.end == item.start):
                negative.append(f"{key}: {item.start} -> {item.end}")
                continue
            if covered_to is not None:
                if item.start < covered_to or (closed and item.start == covered_to):
                    overlaps.append(f"{key}: version starting {item.start}")
                else:
                    expected = covered_to + timedelta(days=1) if closed else covered_to
                    if item.start != expected:
                        gaps.append(f"{key}: {expected} expected, next version {item.start}")
            covered_to = item.end if covered_to is None else max(covered_to, item.end)
    return [
        _result(
            "no_negative_ranges",
            negative,
            "Every version covers at least one day.",
            "version(s) cover no day under this convention.",
        ),
        _result(
            "no_overlaps",
            overlaps,
            "No overlapping validity intervals per key.",
            "version(s) overlap an earlier one; point-in-time joins would fan out.",
        ),
        _result(
            "contiguous_history",
            gaps,
            "Versions are contiguous per key.",
            "gap(s) between versions; facts dated inside them match no version.",
            severity="WARN" if allow_gaps else "FAIL",
        ),
    ]


def _check_current(grouped: dict[str, list[Version]]) -> list[CheckResult]:
    wrong_count: list[str] = []
    mismatched: list[str] = []
    for key, history in grouped.items():
        current = sum(item.is_current for item in history)
        if current != 1:
            wrong_count.append(f"{key}: {current} current rows")
        mismatched.extend(
            f"{key}: version starting {item.start}"
            for item in history
            if item.is_current != item.is_open
        )
    return [
        _result(
            "single_current",
            wrong_count,
            "Exactly one current row per key.",
            "key(s) without exactly one current row.",
        ),
        _result(
            "current_matches_open_end",
            mismatched,
            "Current flag and open-ended valid_to agree.",
            "row(s) where the current flag and the open end disagree.",
        ),
    ]


def _check_collapsed(
    grouped: dict[str, list[Version]], convention: Convention, columns: Iterable[str]
) -> CheckResult:
    name = "unchanged_versions_collapsed"
    available = set(columns)
    missing = [column for column in convention.tracked if column not in available]
    if missing or not convention.tracked:
        reason = f"not in the export: {', '.join(missing)}" if missing else "none declared"
        return CheckResult(name, "SKIP", f"Tracked column(s) {reason}.")
    repeated = [
        f"{key}: version starting {later.start}"
        for key, history in grouped.items()
        for earlier, later in zip(history, history[1:], strict=False)
        if earlier.tracked == later.tracked
    ]
    return _result(
        name,
        repeated,
        "Every version differs from the previous one in a tracked attribute.",
        "version(s) repeat the previous tracked values; snapshots were not collapsed.",
        severity="WARN",
    )


def _check_expected(name: str, actual: int, expected: int | None) -> CheckResult:
    if expected is None:
        return CheckResult(name, "SKIP", f"{actual} found; no expected count given.")
    status = "PASS" if actual == expected else "FAIL"
    return CheckResult(
        name,
        status,
        f"{actual} found, {expected} expected.",
        {"actual": actual, "expected": expected},
    )


def audit(
    rows: Sequence[dict[str, str]],
    convention: Convention,
    *,
    expect_versions: int | None = None,
    expect_keys: int | None = None,
    allow_gaps: bool = False,
) -> list[CheckResult]:
    """Run every structural check on exported rows."""
    versions, problems = parse_versions(rows, convention)
    grouped = _group_by_key(versions)
    # Counted on all rows, so one unparseable row does not also look like a lost key.
    keys = {key for row in rows if (key := _clean(row[convention.key])) is not None}
    duplicates = [
        f"{key} / {start}: {count} rows"
        for (key, start), count in sorted(Counter((v.key, v.start) for v in versions).items())
        if count > 1
    ]
    return [
        _result(
            "parseable_rows",
            problems,
            f"All {len(rows)} rows have a key, valid dates and a current flag.",
            "row(s) could not be parsed and are left out of the checks below.",
        ),
        _result(
            "unique_version_key",
            duplicates,
            f"({convention.key}, {convention.valid_from}) is unique.",
            f"duplicated ({convention.key}, {convention.valid_from}) value(s).",
        ),
        *_check_intervals(grouped, convention, allow_gaps=allow_gaps),
        *_check_current(grouped),
        _check_collapsed(grouped, convention, rows[0].keys()),
        _check_expected("version_count", len(rows), expect_versions),
        _check_expected("key_count", len(keys), expect_keys),
    ]


def _open_end(value: str) -> date | None:
    if value.strip().lower() == "null":
        return None
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("use YYYY-MM-DD, or `null`") from exc


def build_parser() -> argparse.ArgumentParser:
    """Create the CLI argument parser."""
    defaults = Convention()
    parser = argparse.ArgumentParser(
        description="Audit the structure of an SCD Type 2 table exported as CSV (read-only)."
    )
    parser.add_argument("--csv", default="-", help="CSV export to read, or `-` for stdin.")
    parser.add_argument(
        "--interval",
        choices=("closed", "half-open"),
        default=defaults.interval,
        help="Whether valid_to is the last valid day (closed, default) or the first invalid one.",
    )
    parser.add_argument(
        "--open-end",
        type=_open_end,
        default=defaults.open_end,
        metavar="DATE|null",
        help="valid_to value of current rows (default: 9999-12-31).",
    )
    parser.add_argument("--key", default=defaults.key, help="Business key column.")
    parser.add_argument("--valid-from", default=defaults.valid_from, help="Start column.")
    parser.add_argument("--valid-to", default=defaults.valid_to, help="End column.")
    parser.add_argument("--current", default=defaults.current, help="Current flag column.")
    parser.add_argument(
        "--tracked",
        default=",".join(defaults.tracked),
        help="Comma-separated tracked attributes; pass an empty string to skip that check.",
    )
    parser.add_argument("--expect-versions", type=int, help="Expected number of rows.")
    parser.add_argument("--expect-keys", type=int, help="Expected number of distinct keys.")
    parser.add_argument(
        "--allow-gaps",
        action="store_true",
        help="Report gaps between versions as WARN, for histories that may have them.",
    )
    parser.add_argument("--json", action="store_true", help="Print JSON instead of plain text.")
    return parser


def _load(source: str, convention: Convention) -> list[dict[str, str]]:
    raw = sys.stdin.buffer.read() if source == "-" else Path(source).read_bytes()
    # utf-8-sig: PowerShell may prepend a BOM when piping or redirecting.
    return read_rows(io.StringIO(raw.decode("utf-8-sig"), newline=""), convention)


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint: 0 = no FAIL, 1 = at least one FAIL, 2 = input not auditable."""
    args = build_parser().parse_args(argv)
    convention = Convention(
        key=args.key,
        valid_from=args.valid_from,
        valid_to=args.valid_to,
        current=args.current,
        interval=args.interval,
        open_end=args.open_end,
        tracked=tuple(name.strip() for name in args.tracked.split(",") if name.strip()),
    )
    try:
        rows = _load(args.csv, convention)
    except (AuditInputError, OSError, UnicodeDecodeError, csv.Error) as exc:
        print(f"Cannot audit the export: {exc}", file=sys.stderr)
        return 2

    results = audit(
        rows,
        convention,
        expect_versions=args.expect_versions,
        expect_keys=args.expect_keys,
        allow_gaps=args.allow_gaps,
    )
    open_end = "NULL" if convention.open_end is None else convention.open_end.isoformat()
    if args.json:
        payload = {
            "interval": convention.interval,
            "open_end": open_end,
            "results": [asdict(item) for item in results],
        }
        print(json.dumps(payload, indent=2))
    else:
        print(f"SCD2 Audit Report (interval={convention.interval}, open_end={open_end})")
        for item in results:
            print(f"[{item.status}] {item.name}: {item.summary}")
            for example in item.details.get("examples", []):
                print(f"       - {example}")
    return 1 if any(item.status == "FAIL" for item in results) else 0


if __name__ == "__main__":
    raise SystemExit(main())
