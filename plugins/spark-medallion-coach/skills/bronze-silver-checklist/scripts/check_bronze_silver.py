#!/usr/bin/env python3
"""Read-only verifier for the Bronze and Silver tables of a `spark-lakehouse-starter` checkout.

It checks Bronze metadata columns and raw row counts, Silver keys and rules, that no row is
silently lost between Bronze, Silver and quarantine, and the reference counts of
`docs/SANITY_CHECKS.md` §1.

The queries only fetch numbers; `judge` decides what they mean. So the rules are testable
without DuckDB. The host side uses only the standard library. The DuckDB queries run inside
the `reporting` container (which mounts the lakehouse read-only), or locally with `--local`
when `duckdb` is installed. Nothing is written anywhere.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from pathlib import Path

# Where the starter's docker-compose.yml mounts the lakehouse inside the reporting container.
DEFAULT_CONTAINER_LAKEHOUSE = "/opt/workspace/lakehouse"
DEFAULT_SERVICE = "reporting"

METADATA = ("_batch_date", "_ingested_at", "_source_file")

# The last batch date of the loaded data tells which reference counts apply.
WINDOWS = {"2026-01-14": "14d", "2026-07-19": "200d"}


def every(value: int) -> dict[str, tuple[int, int]]:
    """The same reference count for both windows (full-load tables)."""
    return {"14d": (value, value), "200d": (value, value)}


def counts(d14: int | None = None, d200: int | None = None) -> dict[str, tuple[int, int]]:
    """Reference counts per window; a window without one is skipped."""
    out = {}
    if d14 is not None:
        out["14d"] = (d14, d14)
    if d200 is not None:
        out["200d"] = (d200, d200)
    return out


@dataclass(frozen=True)
class Check:
    """One verification query, returning one number.

    With `expect` empty the number counts rows that break the rule, so it must be 0.
    Otherwise the number must lie in the (low, high) range of the loaded window.
    `{t}` is the table being checked, `{name}` another table listed in `uses`, `{q}` its
    quarantine table (read as empty when it does not exist).
    """

    table: str
    name: str
    rule: str
    sql: str
    expect: dict[str, tuple[int, int]] | None = None
    columns: tuple[str, ...] = ()
    uses: tuple[tuple[str, str], ...] = ()
    quarantine: str = ""
    severity: str = "FAIL"


@dataclass
class CheckResult:
    table: str
    name: str
    status: str  # PASS, FAIL, WARN or SKIP
    rule: str
    value: int | None = None
    detail: str = ""


ROWS = "SELECT COUNT(*) FROM {t}"


def unique_check(table: str, keys: tuple[str, ...]) -> Check:
    cols = ", ".join(keys)
    return Check(
        table,
        "unique_key",
        f"one row per ({cols}), no NULL key",
        f"SELECT (SELECT COUNT(*) FROM (SELECT {cols} FROM {{t}} GROUP BY {cols} "
        f"HAVING COUNT(*) > 1)) + (SELECT COUNT(*) FROM {{t}} WHERE "
        + " OR ".join(f"{k} IS NULL" for k in keys)
        + ")",
        columns=keys,
    )


def reconciliation(table: str, bronze: str, quarantine: str) -> Check:
    return Check(
        table,
        "no_silent_loss",
        "Silver rows + quarantine rows = Bronze rows (value = difference)",
        "SELECT ABS((SELECT COUNT(*) FROM {bronze}) - (SELECT COUNT(*) FROM {t}) "
        "- (SELECT COUNT(*) FROM {q}))",
        uses=(("bronze", bronze),),
        quarantine=quarantine,
    )


def bronze_checks(name: str, expect: dict[str, tuple[int, int]]) -> list[Check]:
    table = f"bronze/{name}"
    listed = ", ".join(METADATA)
    return [
        Check(
            table,
            "metadata_columns",
            f"has {listed} (value = missing columns)",
            "",  # answered from the table's schema, not by a query
        ),
        Check(
            table,
            "metadata_filled",
            f"{listed} are never NULL",
            "SELECT COUNT(*) FROM {t} WHERE " + " OR ".join(f"{c} IS NULL" for c in METADATA),
            columns=METADATA,
        ),
        Check(
            table,
            "row_count",
            "raw row count matches SANITY_CHECKS §1 (more = a re-run appended twice)",
            ROWS,
            expect=expect,
        ),
    ]


def build_checks() -> list[Check]:
    checks: list[Check] = []
    for name, expect in (
        ("clients", every(300)),
        ("projects", every(800)),
        ("survey_questions", every(10)),
        ("employees", counts(16_800, 240_000)),
        ("timesheets", counts(36_368, 507_382)),
        ("fx_rates", counts(60, 852)),
        ("invoices", counts(4_445, 62_480)),
        ("expenses", counts(7_191, 101_491)),
        ("crm_events", counts(42_507, 601_497)),
        ("employee_surveys", counts(787, 2_059)),
    ):
        checks.extend(bronze_checks(name, expect))
    checks.append(
        Check(
            "bronze/invoices",
            "raw_dates_kept",
            "DD.MM.YYYY strings in issued_at are still as delivered",
            "SELECT COUNT(*) FROM {t} WHERE regexp_full_match(CAST(issued_at AS VARCHAR), "
            r"'\d{2}\.\d{2}\.\d{4}')",
            expect=counts(441),
            columns=("issued_at",),
        )
    )

    clients = "silver/silver_clients"
    checks += [
        unique_check(clients, ("client_id",)),
        reconciliation(clients, "bronze/clients", "silver_quarantine/clients"),
        Check(clients, "row_count", "300 clients", ROWS, expect=every(300)),
    ]
    projects = "silver/silver_projects"
    checks += [
        unique_check(projects, ("project_id",)),
        reconciliation(projects, "bronze/projects", "silver_quarantine/projects"),
        Check(projects, "row_count", "800 projects", ROWS, expect=every(800)),
    ]
    crm = "silver/silver_crm_events"
    checks += [
        unique_check(crm, ("event_id", "_batch_date")),
        reconciliation(crm, "bronze/crm_events", "silver_quarantine/crm_events"),
        Check(
            crm,
            "vip_skew_events",
            "VIP_CORP_001 events (45% of the 14-day slice)",
            "SELECT COUNT(*) FROM {t} WHERE client_id = 'VIP_CORP_001'",
            expect=counts(19_151),
            columns=("client_id",),
        ),
    ]
    timesheets = "silver/silver_timesheets"
    checks += [
        unique_check(timesheets, ("ts_id", "_batch_date")),
        reconciliation(timesheets, "bronze/timesheets", "silver_quarantine/timesheets"),
        Check(
            timesheets,
            "invalid_rows_removed",
            "no NULL project_id and 0 < hours <= 24",
            "SELECT COUNT(*) FROM {t} WHERE project_id IS NULL OR hours IS NULL "
            "OR hours <= 0 OR hours > 24",
            columns=("project_id", "hours"),
        ),
        Check(
            timesheets,
            "row_count",
            "valid rows after dedup (the tie-breaker allows a 2-row range)",
            ROWS,
            expect={"14d": (26_709, 26_711)},
        ),
    ]
    employees = "silver/silver_employees_scd2"
    checks += [
        Check(
            employees,
            "one_current_version",
            "exactly one current version per employee",
            "SELECT COUNT(*) FROM (SELECT emp_id FROM {t} GROUP BY emp_id "
            "HAVING COUNT(*) FILTER (WHERE is_current) <> 1)",
            columns=("emp_id", "is_current"),
        ),
        Check(
            employees,
            "no_overlapping_versions",
            "validity intervals of one employee do not overlap (valid_to is inclusive)",
            # Number each employee's versions by start date. A later-numbered version that starts
            # before an earlier one ends overlaps it; two versions with the same start do too.
            "WITH v AS (SELECT emp_id, valid_from, valid_to, ROW_NUMBER() OVER "
            "(PARTITION BY emp_id ORDER BY valid_from, valid_to) AS n FROM {t}) "
            "SELECT COUNT(*) FROM v a JOIN v b ON a.emp_id = b.emp_id AND a.n < b.n "
            "AND b.valid_from <= a.valid_to",
            columns=("emp_id", "valid_from", "valid_to"),
        ),
        Check(
            employees,
            "version_count",
            "SCD Type 2 versions",
            ROWS,
            expect=counts(d200=1_399),
        ),
    ]
    fx = "silver/silver_fx_rates_daily"
    checks += [
        unique_check(fx, ("calendar_date", "currency_from", "currency_to")),
        Check(
            fx,
            "no_null_rate",
            "weekends are forward-filled",
            "SELECT COUNT(*) FROM {t} WHERE rate IS NULL",
            columns=("rate",),
        ),
        Check(
            fx,
            "calendar_spine",
            "days x 6 currency pairs",
            ROWS,
            expect=counts(84, 1_200),
        ),
    ]
    invoices = "silver/silver_invoices"
    checks += [
        unique_check(invoices, ("inv_id", "_batch_date")),
        reconciliation(invoices, "bronze/invoices", "silver_quarantine/invoices"),
        Check(
            invoices,
            "orphans_quarantined",
            "PRJ_ORPHAN_* invoices are in quarantine",
            "SELECT COUNT(*) FROM {q} WHERE project_id LIKE 'PRJ_ORPHAN%'",
            expect=counts(43),
            quarantine="silver_quarantine/invoices",
        ),
        Check(
            invoices,
            "credit_notes_kept",
            "negative amounts stay in Silver",
            "SELECT COUNT(*) FROM {t} WHERE amount < 0",
            expect=counts(450),
            columns=("amount",),
        ),
        Check(
            invoices,
            "open_invoices_kept",
            "unpaid invoices stay in Silver",
            "SELECT COUNT(*) FROM {t} WHERE paid_date IS NULL",
            expect=counts(1_335),
            columns=("paid_date",),
        ),
        Check(
            invoices,
            "eur_amount_filled",
            "every invoice has an EUR amount",
            "SELECT COUNT(*) FROM {t} WHERE amount_eur IS NULL",
            columns=("amount_eur",),
        ),
    ]
    expenses = "silver/silver_expenses"
    checks += [
        unique_check(expenses, ("exp_id", "_batch_date")),
        reconciliation(expenses, "bronze/expenses", "silver_quarantine/expenses"),
        Check(
            expenses,
            "eur_amount_filled",
            "every expense has an EUR amount",
            "SELECT COUNT(*) FROM {t} WHERE amount_eur IS NULL",
            columns=("amount_eur",),
        ),
        Check(expenses, "row_count", "distinct expenses", ROWS, expect=counts(6_552)),
    ]
    responses = "silver/silver_survey_responses"
    checks += [
        unique_check(responses, ("survey_id", "_batch_date")),
        reconciliation(responses, "bronze/employee_surveys", "silver_quarantine/survey_responses"),
        Check(
            responses,
            "enps_in_range",
            "enps_score is between 0 and 10",
            "SELECT COUNT(*) FROM {t} WHERE enps_score IS NULL OR enps_score < 0 "
            "OR enps_score > 10",
            columns=("enps_score",),
        ),
    ]
    checks.append(
        Check(
            "silver/silver_survey_answers",
            "scores_in_range",
            "numeric_score is inside the question's scale",
            "SELECT COUNT(*) FROM {t} WHERE numeric_score < scale_min OR numeric_score > scale_max",
            columns=("numeric_score", "scale_min", "scale_max"),
        )
    )
    for name in (
        "clients",
        "projects",
        "crm_events",
        "timesheets",
        "employees",
        "fx_rates",
        "invoices",
        "expenses",
        "survey_responses",
        "survey_answers",
    ):
        checks.append(
            Check(
                f"silver_quarantine/{name}",
                "reasons_recorded",
                "every row has a non-empty dq_reasons and a _batch_date",
                "SELECT COUNT(*) FROM {t} WHERE dq_reasons IS NULL OR len(dq_reasons) = 0 "
                "OR _batch_date IS NULL",
                columns=("dq_reasons", "_batch_date"),
            )
        )
    return checks


CHECKS: list[Check] = build_checks()

PROBE = r"""
import json, os
import duckdb

spec = json.loads(__SPEC__)
root = spec["root"]
scan_kind = os.environ.get("BSC_SCAN", "delta")

def exists(rel):
    path = os.path.join(root, rel)
    return os.path.isdir(os.path.join(path, "_delta_log") if scan_kind == "delta" else path)

def scan(rel):
    path = os.path.join(root, rel).replace("'", "''")
    if scan_kind == "parquet":
        return "read_parquet('" + path + "/*.parquet')"
    return "delta_scan('" + path + "')"

con = duckdb.connect(":memory:")
if scan_kind == "delta":
    try:
        con.execute("LOAD delta")
    except duckdb.Error:
        con.execute("INSTALL delta; LOAD delta")

def columns(rel):
    return {r[0] for r in con.execute("DESCRIBE SELECT * FROM " + scan(rel)).fetchall()}

last = []
for rel in spec["daily"]:
    try:
        if exists(rel):
            sql = "SELECT CAST(MAX(_batch_date) AS VARCHAR) FROM " + scan(rel)
            value = con.execute(sql).fetchone()[0]
            if value:
                last.append(value[:10])
    except duckdb.Error:
        pass
print(json.dumps({"last_batch_date": max(last) if last else None}))

for check in spec["checks"]:
    out = {"table": check["table"], "name": check["name"]}
    try:
        table, quarantine = check["table"], check["quarantine"]
        needed = [table] + [rel for _, rel in check["uses"]]
        missing = [rel for rel in needed if not exists(rel)]
        if quarantine and "{t}" not in check["sql"] and not exists(quarantine):
            missing.append(quarantine)
        if missing:
            out["missing"] = missing
        elif not check["sql"]:
            out["value"] = len([c for c in spec["metadata"] if c not in columns(table)])
        else:
            absent = [c for c in check["columns"] if c not in columns(table)]
            if absent:
                out["skip"] = "column(s) not in this table: " + ", ".join(absent)
            else:
                sql = check["sql"].replace("{t}", scan(table))
                for key, rel in check["uses"]:
                    sql = sql.replace("{" + key + "}", scan(rel))
                if quarantine:
                    empty = "(SELECT 1 WHERE FALSE) AS no_quarantine"
                    sql = sql.replace("{q}", scan(quarantine) if exists(quarantine) else empty)
                out["value"] = con.execute(sql).fetchone()[0]
    except Exception as exc:
        out["error"] = str(exc).splitlines()[0][:300]
    print(json.dumps(out))
"""


def build_probe(root: str, checks: Sequence[Check] = CHECKS) -> str:
    spec = {
        "root": root,
        "metadata": METADATA,
        "daily": ["bronze/crm_events", "bronze/timesheets", "bronze/employees"],
        "checks": [asdict(c) for c in checks],
    }
    return PROBE.replace("__SPEC__", repr(json.dumps(spec)))


def judge(check: Check, row: dict | None, window: str | None) -> CheckResult:
    """Decide the status of one check from what the probe returned for it."""
    result = CheckResult(check.table, check.name, "SKIP", check.rule)
    if row is None:
        result.status, result.detail = "FAIL", "no result from the probe"
    elif "error" in row:
        result.status, result.detail = "FAIL", "query error: " + row["error"]
    elif "missing" in row:
        result.detail = "not built yet: " + ", ".join(row["missing"])
        # All ten Bronze datasets are required, so a missing one is a finding, not a skip.
        if check.table.startswith("bronze/") and check.name == "row_count":
            result.status = check.severity
    elif "skip" in row:
        result.detail = row["skip"]
    else:
        value = result.value = row["value"]
        if check.expect is None:
            result.status = "PASS" if value == 0 else check.severity
        elif window not in check.expect:
            result.detail = f"no reference count for this data window (found {value})"
        else:
            low, high = check.expect[window]
            wanted = str(low) if low == high else f"{low}..{high}"
            result.status = "PASS" if low <= value <= high else check.severity
            result.detail = f"expected {wanted}" if result.status != "PASS" else ""
    return result


def interpret(lines: Sequence[str], checks: Sequence[Check] = CHECKS) -> list[CheckResult]:
    """Turn the probe's JSON lines into results, in the order of `checks`."""
    by_key, window = {}, None
    for line in lines:
        line = line.strip()
        if not line.startswith("{"):
            continue
        row = json.loads(line)
        if "last_batch_date" in row:
            window = WINDOWS.get(row["last_batch_date"])
        else:
            by_key[(row["table"], row["name"])] = row
    return [judge(c, by_key.get((c.table, c.name)), window) for c in checks]


def run_probe(
    project_root: Path,
    local: bool,
    lakehouse: Path | None,
    service: str = DEFAULT_SERVICE,
    container_lakehouse: str = DEFAULT_CONTAINER_LAKEHOUSE,
) -> tuple[list[str], str]:
    """Run the probe and return (stdout lines, error message)."""
    if local:
        root = str((lakehouse or project_root / "lakehouse").resolve())
        cmd = [sys.executable, "-"]
    else:
        root = container_lakehouse
        cmd = ["docker", "compose", "exec", "-T", service, "python", "-"]
    try:
        proc = subprocess.run(
            cmd,
            input=build_probe(root),
            cwd=project_root,
            capture_output=True,
            text=True,
            timeout=600,
            check=False,
        )
    except FileNotFoundError:
        return [], "docker not found: start Docker Desktop, or use --local with duckdb installed"
    except subprocess.TimeoutExpired:
        return [], "the probe took longer than 10 minutes"
    if proc.returncode != 0:
        last = (proc.stderr or proc.stdout).strip().splitlines()[-1:] or ["unknown error"]
        return [], f"probe failed: {last[0][:300]}"
    return proc.stdout.splitlines(), ""


def format_report(results: Sequence[CheckResult]) -> str:
    lines = []
    for r in results:
        bad = r.status in ("FAIL", "WARN") and r.value is not None
        value = f" [value {r.value}]" if bad else ""
        note = f" — {r.detail}" if r.detail else ""
        lines.append(f"[{r.status:<4}] {r.table}.{r.name}{value}: {r.rule}{note}")
    tally = {s: sum(r.status == s for r in results) for s in ("PASS", "FAIL", "WARN", "SKIP")}
    lines.append(", ".join(f"{n} {s}" for s, n in tally.items()))
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--project-root", type=Path, default=Path("."), help="spark-lakehouse-starter checkout"
    )
    parser.add_argument(
        "--local",
        action="store_true",
        help="run DuckDB on this machine instead of in the reporting container",
    )
    parser.add_argument("--lakehouse", type=Path, default=None, help="lakehouse folder for --local")
    parser.add_argument("--service", default=DEFAULT_SERVICE, help="compose service with DuckDB")
    parser.add_argument(
        "--container-lakehouse",
        default=DEFAULT_CONTAINER_LAKEHOUSE,
        help="lakehouse path inside that service",
    )
    parser.add_argument("--json", action="store_true", help="print results as JSON")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    lines, error = run_probe(
        args.project_root.resolve(),
        args.local,
        args.lakehouse,
        args.service,
        args.container_lakehouse,
    )
    if error:
        # Nothing was checked, which is not the same as a check that failed.
        print(f"Cannot check the lakehouse: {error}", file=sys.stderr)
        return 2
    results = interpret(lines)
    if args.json:
        print(json.dumps([asdict(r) for r in results], indent=2))
    else:
        print(format_report(results))
    return 1 if any(r.status == "FAIL" for r in results) else 0


if __name__ == "__main__":
    raise SystemExit(main())
