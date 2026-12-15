#!/usr/bin/env python3
"""Read-only verifier for the Gold marts of a `spark-lakehouse-starter` checkout.

It checks each Gold mart against the KPI definitions in `docs/SANITY_CHECKS.md` §2:
grain uniqueness, the metric formulas, signs and ranges, and reconciliation with Silver.
It also checks that `reporting/` reads only Gold tables and `dq_audit_results`.

The host side uses only the standard library. The DuckDB queries run inside the `reporting`
container (which mounts the lakehouse read-only), or locally with `--local` when `duckdb` is
installed. Nothing is written anywhere.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path

# Two amounts or percentages count as equal when they agree to 0.01.
TOLERANCE = 0.01

# Where the starter's docker-compose.yml mounts the lakehouse inside the reporting container.
DEFAULT_CONTAINER_LAKEHOUSE = "/opt/workspace/lakehouse"
DEFAULT_SERVICE = "reporting"


@dataclass(frozen=True)
class Check:
    """One verification query.

    `failed_sql` returns one number: rows (or groups) that break the rule. `{t}` is the mart
    being checked; other `{name}` placeholders are tables listed in `uses`. The check is
    skipped when a table or one of `columns` does not exist yet.
    """

    table: str
    name: str
    rule: str
    failed_sql: str
    columns: tuple[str, ...] = ()
    uses: tuple[str, ...] = ()
    severity: str = "FAIL"


@dataclass
class CheckResult:
    table: str
    name: str
    status: str  # PASS, FAIL, WARN or SKIP
    rule: str
    failed: int | None = None
    total: int | None = None
    detail: str = ""
    hints: list[str] = field(default_factory=list)


def _diff(a: str, b: str) -> str:
    return f"ABS(COALESCE({a}, 0) - COALESCE({b}, 0)) > {TOLERANCE}"


def grain_checks(table: str, grain: tuple[str, ...]) -> list[Check]:
    keys = ", ".join(grain)
    not_null = " OR ".join(f"{c} IS NULL" for c in grain)
    return [
        Check(
            table,
            "not_empty",
            "the mart has rows (every other check passes on an empty table)",
            "SELECT CASE WHEN COUNT(*) = 0 THEN 1 ELSE 0 END FROM {t}",
        ),
        Check(
            table,
            "grain_unique",
            f"one row per ({keys})",
            f"SELECT COUNT(*) FROM (SELECT {keys} FROM {{t}} GROUP BY {keys} HAVING COUNT(*) > 1)",
            columns=grain,
        ),
        Check(
            table,
            "grain_not_null",
            f"no NULL in ({keys})",
            f"SELECT COUNT(*) FROM {{t}} WHERE {not_null}",
            columns=grain,
        ),
    ]


PROJECTS = "gold/gold_project_profitability"
SUMMARY = "gold/gold_project_profitability_summary"
DEPARTMENTS = "gold/gold_department_finance"
CLIENTS = "gold/gold_client_engagement"
ENPS = "gold/gold_hr_enps_analytics"
CHURN = "gold/gold_employee_churn_features"
ATTRITION = "gold/gold_hr_attrition"
COMMENTS = "gold/gold_survey_comments"
# Tables a check compares its mart with (`uses`): Silver, and the monthly mart for the summary.
SILVER = {
    "invoices": "silver/silver_invoices",
    "expenses": "silver/silver_expenses",
    "timesheets": "silver/silver_timesheets",
    "crm_events": "silver/silver_crm_events",
    "monthly": PROJECTS,
}
# Rates the HR marts round to 4 decimals.
RATE_TOLERANCE = 0.0001
# The only columns gold_survey_comments may have (architecture §2.3). An allow-list, so any new
# column next to the free text (emp_id, survey_date, manager_id, ...) is caught.
COMMENT_COLUMNS = (
    "comment_id",
    "survey_wave",
    "department",
    "seniority_level",
    "work_mode",
    "attributes_suppressed",
    "question_id",
    "dimension",
    "numeric_score",
    "enps_category",
    "comment_text",
    "_gold_updated_at",
)
# Smallest group of people whose comments may share the visible attributes.
MIN_COMMENT_GROUP = 5

CHECKS: tuple[Check, ...] = (
    # --- gold_project_profitability (SANITY_CHECKS §2.2, §2.3) ---
    *grain_checks(PROJECTS, ("project_id", "year_month")),
    Check(
        PROJECTS,
        "net_revenue_formula",
        "net_revenue_eur = invoiced_revenue_eur + credit_notes_eur",
        "SELECT COUNT(*) FROM {t} WHERE "
        + _diff("net_revenue_eur", "invoiced_revenue_eur + credit_notes_eur"),
        columns=("net_revenue_eur", "invoiced_revenue_eur", "credit_notes_eur"),
    ),
    Check(
        PROJECTS,
        "credit_notes_not_positive",
        "credit_notes_eur <= 0",
        "SELECT COUNT(*) FROM {t} WHERE credit_notes_eur > 0",
        columns=("credit_notes_eur",),
    ),
    Check(
        PROJECTS,
        "gross_margin_formula",
        "gross_margin_eur = net_revenue_eur - labor_cost_eur",
        "SELECT COUNT(*) FROM {t} WHERE "
        + _diff("gross_margin_eur", "net_revenue_eur - labor_cost_eur"),
        columns=("gross_margin_eur", "net_revenue_eur", "labor_cost_eur"),
    ),
    Check(
        PROJECTS,
        "gross_margin_pct_zero_guard",
        "gross_margin_pct is NULL when net_revenue_eur = 0",
        f"SELECT COUNT(*) FROM {{t}} WHERE ABS(net_revenue_eur) < {TOLERANCE} "
        "AND gross_margin_pct IS NOT NULL",
        columns=("gross_margin_pct", "net_revenue_eur"),
    ),
    Check(
        PROJECTS,
        "gross_margin_pct_filled",
        "gross_margin_pct is filled where net_revenue_eur >= 0.01 (NULL only at zero or negative "
        "revenue)",
        f"SELECT COUNT(*) FROM {{t}} WHERE net_revenue_eur >= {TOLERANCE} "
        "AND gross_margin_pct IS NULL",
        columns=("gross_margin_pct", "net_revenue_eur"),
    ),
    Check(
        PROJECTS,
        "gross_margin_pct_formula",
        "gross_margin_pct = gross_margin_eur / net_revenue_eur × 100 where it is filled",
        "SELECT COUNT(*) FROM {t} WHERE gross_margin_pct IS NOT NULL AND "
        + _diff("gross_margin_pct", "gross_margin_eur / net_revenue_eur * 100"),
        columns=("gross_margin_pct", "gross_margin_eur", "net_revenue_eur"),
    ),
    Check(
        PROJECTS,
        "budget_utilization_formula",
        "budget_utilization_pct = labor_cost_eur / budget_eur × 100 where budget_eur > 0",
        "SELECT COUNT(*) FROM {t} WHERE budget_eur > 0 AND "
        + _diff("budget_utilization_pct", "labor_cost_eur / budget_eur * 100"),
        columns=("budget_utilization_pct", "labor_cost_eur", "budget_eur"),
    ),
    Check(
        PROJECTS,
        "labor_cost_not_negative",
        "labor_cost_eur >= 0",
        "SELECT COUNT(*) FROM {t} WHERE labor_cost_eur < 0",
        columns=("labor_cost_eur",),
    ),
    Check(
        PROJECTS,
        "net_revenue_matches_silver",
        "per project, SUM(net_revenue_eur) = SUM(silver_invoices.amount_eur)",
        "SELECT COUNT(*) FROM ("
        "SELECT project_id, SUM(net_revenue_eur) AS g FROM {t} GROUP BY project_id) g "
        "FULL JOIN (SELECT project_id, SUM(amount_eur) AS s FROM {invoices} GROUP BY project_id) s "
        "USING (project_id) WHERE " + _diff("g", "s"),
        columns=("project_id", "net_revenue_eur"),
        uses=("invoices",),
    ),
    Check(
        PROJECTS,
        "billable_hours_match_silver",
        "per project, SUM(billable_hours) = SUM(silver_timesheets.hours)",
        "SELECT COUNT(*) FROM ("
        "SELECT project_id, SUM(billable_hours) AS g FROM {t} GROUP BY project_id) g "
        "FULL JOIN (SELECT project_id, SUM(hours) AS s FROM {timesheets} GROUP BY project_id) s "
        "USING (project_id) WHERE " + _diff("g", "s"),
        columns=("project_id", "billable_hours"),
        uses=("timesheets",),
    ),
    # --- gold_project_profitability_summary (one row per project over all months) ---
    *grain_checks(SUMMARY, ("project_id",)),
    Check(
        SUMMARY,
        "summary_matches_monthly",
        "per project, net revenue, billable hours and labour cost = the sums of its monthly rows",
        "SELECT COUNT(*) FROM {t} s FULL JOIN (SELECT project_id, SUM(net_revenue_eur) AS r, "
        "SUM(billable_hours) AS h, SUM(labor_cost_eur) AS c FROM {monthly} GROUP BY project_id) m "
        "USING (project_id) WHERE "
        + " OR ".join(
            _diff(a, b)
            for a, b in (
                ("s.net_revenue_eur", "m.r"),
                ("s.billable_hours", "m.h"),
                ("s.labor_cost_eur", "m.c"),
            )
        ),
        columns=("project_id", "net_revenue_eur", "billable_hours", "labor_cost_eur"),
        uses=("monthly",),
    ),
    Check(
        SUMMARY,
        "summary_budget_utilization_formula",
        "budget_utilization_pct = labor_cost_eur / budget_eur × 100 where budget_eur > 0",
        "SELECT COUNT(*) FROM {t} WHERE budget_eur > 0 AND "
        + _diff("budget_utilization_pct", "labor_cost_eur / budget_eur * 100"),
        columns=("budget_utilization_pct", "labor_cost_eur", "budget_eur"),
    ),
    # --- gold_department_finance ---
    *grain_checks(DEPARTMENTS, ("department", "category", "year_month")),
    Check(
        DEPARTMENTS,
        "expenses_match_silver",
        "SUM(expense_count) = silver_expenses rows and SUM(total_expense_eur) = SUM(amount_eur)",
        "SELECT CASE WHEN (SELECT COUNT(*) FROM {expenses}) "
        "<> COALESCE((SELECT SUM(expense_count) FROM {t}), 0) "
        "OR ABS(COALESCE((SELECT SUM(amount_eur) FROM {expenses}), 0) - "
        f"COALESCE((SELECT SUM(total_expense_eur) FROM {{t}}), 0)) > {TOLERANCE} "
        "THEN 1 ELSE 0 END",
        columns=("expense_count", "total_expense_eur"),
        uses=("expenses",),
    ),
    Check(
        DEPARTMENTS,
        "utilization_formula",
        "billable_utilization_pct = billable_hours / available_hours × 100 where available > 0",
        "SELECT COUNT(*) FROM {t} WHERE available_hours > 0 AND "
        + _diff("billable_utilization_pct", "billable_hours / available_hours * 100"),
        columns=("billable_utilization_pct", "billable_hours", "available_hours"),
    ),
    Check(
        DEPARTMENTS,
        "utilization_above_100",
        "billable_utilization_pct <= 100 (weekend hours can push it over: a warning)",
        "SELECT COUNT(*) FROM {t} WHERE billable_utilization_pct > 100",
        columns=("billable_utilization_pct",),
        severity="WARN",
    ),
    # --- gold_client_engagement ---
    *grain_checks(CLIENTS, ("client_id", "client_tier", "event_type", "event_date")),
    Check(
        CLIENTS,
        "events_match_silver",
        "SUM(event_count) = silver_crm_events rows (every event counted once)",
        "SELECT CASE WHEN (SELECT COUNT(*) FROM {crm_events}) "
        "<> COALESCE((SELECT SUM(event_count) FROM {t}), 0) THEN 1 ELSE 0 END",
        columns=("event_count",),
        uses=("crm_events",),
    ),
    Check(
        CLIENTS,
        "counts_within_events",
        "event_count > 0; latency samples, rate-limited and critical-ticket counts <= event_count",
        "SELECT COUNT(*) FROM {t} WHERE event_count <= 0 "
        "OR COALESCE(latency_sample_count, 0) > event_count "
        "OR COALESCE(rate_limited_count, 0) > event_count "
        "OR COALESCE(critical_ticket_count, 0) > event_count",
        columns=(
            "event_count",
            "latency_sample_count",
            "rate_limited_count",
            "critical_ticket_count",
        ),
    ),
    Check(
        CLIENTS,
        "latency_only_for_api_calls",
        "avg and p95 latency are NULL for every event type except api_call",
        "SELECT COUNT(*) FROM {t} WHERE event_type <> 'api_call' "
        "AND (avg_api_latency_ms IS NOT NULL OR p95_api_latency_ms IS NOT NULL)",
        # Column names, not secrets: gitleaks reads "api_latency_ms" as an API key.
        columns=("event_type", "avg_api_latency_ms", "p95_api_latency_ms"),  # gitleaks:allow
    ),
    # --- gold_hr_enps_analytics (SANITY_CHECKS §2.1) ---
    *grain_checks(ENPS, ("department", "seniority_level", "work_mode", "survey_wave")),
    Check(
        ENPS,
        "enps_in_range",
        "enps_score between -100 and +100",
        "SELECT COUNT(*) FROM {t} WHERE enps_score < -100 OR enps_score > 100",
        columns=("enps_score",),
    ),
    Check(
        ENPS,
        "enps_filled",
        "enps_score is filled wherever respondent_count > 0",
        "SELECT COUNT(*) FROM {t} WHERE respondent_count > 0 AND enps_score IS NULL",
        columns=("enps_score", "respondent_count"),
    ),
    Check(
        ENPS,
        "respondents_add_up",
        "promoter_count + passive_count + detractor_count = respondent_count",
        "SELECT COUNT(*) FROM {t} WHERE "
        "promoter_count + passive_count + detractor_count <> respondent_count",
        columns=("promoter_count", "passive_count", "detractor_count", "respondent_count"),
    ),
    Check(
        ENPS,
        "enps_formula",
        "enps_score = (promoters - detractors) / respondents × 100 (passives in the denominator)",
        "SELECT COUNT(*) FROM {t} WHERE respondent_count > 0 AND enps_score IS NOT NULL AND "
        + _diff("enps_score", "(promoter_count - detractor_count) * 100.0 / respondent_count"),
        columns=("enps_score", "promoter_count", "detractor_count", "respondent_count"),
    ),
    # --- gold_hr_attrition (terminations within 90 days of each wave) ---
    *grain_checks(ATTRITION, ("department", "work_mode", "compa_ratio_bucket", "survey_wave")),
    Check(
        ATTRITION,
        "terminations_within_headcount",
        "headcount > 0 and voluntary + involuntary terminations <= headcount",
        "SELECT COUNT(*) FROM {t} WHERE headcount <= 0 OR voluntary_terminations < 0 "
        "OR involuntary_terminations < 0 "
        "OR voluntary_terminations + involuntary_terminations > headcount",
        columns=("headcount", "voluntary_terminations", "involuntary_terminations"),
    ),
    Check(
        ATTRITION,
        "attrition_rate_formula",
        "voluntary, involuntary and total attrition rate = terminations / headcount (0 to 1)",
        "SELECT COUNT(*) FROM {t} WHERE headcount > 0 AND ("
        + " OR ".join(
            f"ABS(COALESCE({rate}, -1) - ({count}) * 1.0 / headcount) > {RATE_TOLERANCE}"
            for rate, count in (
                ("voluntary_attrition_rate", "voluntary_terminations"),
                ("involuntary_attrition_rate", "involuntary_terminations"),
                ("total_attrition_rate", "voluntary_terminations + involuntary_terminations"),
            )
        )
        + ")",
        columns=(
            "headcount",
            "voluntary_terminations",
            "involuntary_terminations",
            "voluntary_attrition_rate",
            "involuntary_attrition_rate",
            "total_attrition_rate",
        ),
    ),
    # --- gold_survey_comments (free text: privacy first) ---
    *grain_checks(COMMENTS, ("comment_id",)),
    Check(
        COMMENTS,
        "comment_text_filled",
        "every row has a non-blank comment_text",
        "SELECT COUNT(*) FROM {t} WHERE comment_text IS NULL OR TRIM(comment_text) = ''",
        columns=("comment_text",),
    ),
    Check(
        COMMENTS,
        "only_documented_columns",
        "no column beyond the 12 documented ones, so nothing next to the text identifies a person",
        "SELECT COUNT(*) FROM (DESCRIBE SELECT * FROM {t}) WHERE column_name NOT IN ("
        + ", ".join(f"'{c}'" for c in COMMENT_COLUMNS)
        + ")",
    ),
    Check(
        COMMENTS,
        "visible_groups_of_5",
        f"every group of rows with the same visible wave, department, seniority, work mode and "
        f"eNPS category has at least {MIN_COMMENT_GROUP} rows (each person has at least one, so "
        "fewer rows is always fewer people)",
        "SELECT COUNT(*) FROM (SELECT 1 FROM {t} GROUP BY survey_wave, department, "
        f"seniority_level, work_mode, enps_category HAVING COUNT(*) < {MIN_COMMENT_GROUP})",
        columns=("survey_wave", "department", "seniority_level", "work_mode", "enps_category"),
    ),
    Check(
        COMMENTS,
        "suppressed_rows_hide_attributes",
        "attributes_suppressed rows show no seniority_level or work_mode",
        "SELECT COUNT(*) FROM {t} WHERE attributes_suppressed "
        "AND (seniority_level IS NOT NULL OR work_mode IS NOT NULL)",
        columns=("attributes_suppressed", "seniority_level", "work_mode"),
    ),
    Check(
        COMMENTS,
        "hidden_category_hides_score",
        "where enps_category is NULL, the Q01 and OVERALL score is NULL too (it is the eNPS score)",
        "SELECT COUNT(*) FROM {t} WHERE enps_category IS NULL "
        "AND question_id IN ('Q01', 'OVERALL') AND numeric_score IS NOT NULL",
        columns=("enps_category", "question_id", "numeric_score"),
    ),
    # --- gold_employee_churn_features (SANITY_CHECKS §2.4) ---
    *grain_checks(CHURN, ("emp_id", "snapshot_wave")),
    Check(
        CHURN,
        "compa_ratio_formula",
        "compa_ratio = hourly_rate_eur / peer_median_rate_eur (the mart's own stored median; "
        "whether that is a median, not a mean, is a manual check)",
        "SELECT COUNT(*) FROM {t} WHERE peer_median_rate_eur > 0 AND "
        + _diff("compa_ratio", "hourly_rate_eur / peer_median_rate_eur"),
        columns=("compa_ratio", "hourly_rate_eur", "peer_median_rate_eur"),
    ),
)

HINTS: dict[str, list[str]] = {
    "not_empty": ["An empty Silver input or a failed join wrote 0 rows: check the job's inputs."],
    "gross_margin_pct_filled": ["The margin % guard is too wide: NULL only when revenue <= 0."],
    "enps_filled": ["eNPS must be computed whenever a cell has respondents."],
    "grain_unique": ["A join or union duplicated rows: check the keys you group and join on."],
    "net_revenue_matches_silver": [
        "Revenue lost or added between Silver and Gold: check the join to projects and "
        "that credit notes stay negative.",
    ],
    "billable_hours_match_silver": [
        "Hours lost or doubled between Silver and Gold: a join that drops or repeats "
        "timesheets (for example overlapping SCD2 versions). See the checklist for labour cost.",
    ],
    "gross_margin_pct_zero_guard": ["Return NULL when net revenue is 0 (SANITY_CHECKS §2.3)."],
    "enps_formula": ["Passives (7–8) count in the denominator (SANITY_CHECKS §2.1)."],
    "expenses_match_silver": ["Expense rows lost between Silver and Gold, or counted twice."],
    "summary_matches_monthly": [
        "The summary and the monthly mart were built from different Silver data: if the second "
        "write failed, re-run the date.",
    ],
    "events_match_silver": ["CRM events lost or counted twice: check the grain and the date."],
    "latency_only_for_api_calls": ["Latency belongs to api_call events only; others stay NULL."],
    "attrition_rate_formula": ["Rates are terminations / headcount as a share (0–1), not %."],
    "only_documented_columns": [
        "A new column next to the free text can tie a comment to a person: drop it, or document "
        "it and add it to COMMENT_COLUMNS.",
    ],
    "visible_groups_of_5": [
        "A small group is visible: blank more attributes (architecture §2.3 suppression steps).",
    ],
    "suppressed_rows_hide_attributes": [
        "Small groups must lose seniority and work mode first (architecture §2.3 privacy rules).",
    ],
    "hidden_category_hides_score": [
        "The Q01/OVERALL score is the eNPS score: it gives a hidden category away.",
    ],
}

# The probe runs where DuckDB is: inside the reporting container, or locally with --local.
# It only reads. __SPEC__ is replaced with the JSON list of checks and paths.
PROBE = r"""
import json, os, sys
import duckdb

spec = json.loads(__SPEC__)
root = spec["root"]
scan_kind = os.environ.get("GOLD_KPI_SCAN", "delta")

def exists(rel):
    return os.path.isdir(os.path.join(root, rel, "_delta_log"))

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

columns = {}
for check in spec["checks"]:
    out = {"table": check["table"], "name": check["name"]}
    tables = {"t": check["table"], **{u: spec["silver"][u] for u in check["uses"]}}
    missing = [rel for rel in tables.values() if not exists(rel)]
    if missing:
        out["skip"] = "not built yet: " + ", ".join(missing)
        print(json.dumps(out)); continue
    rel = check["table"]
    if rel not in columns:
        columns[rel] = {r[0] for r in con.execute("DESCRIBE SELECT * FROM " + scan(rel)).fetchall()}
    absent = [c for c in check["columns"] if c not in columns[rel]]
    if absent:
        out["skip"] = "column(s) not in this mart: " + ", ".join(absent)
        print(json.dumps(out)); continue
    sql = check["failed_sql"]
    for key, rel_path in tables.items():
        sql = sql.replace("{" + key + "}", scan(rel_path))
    try:
        failed = con.execute(sql).fetchone()[0]
        total = con.execute("SELECT COUNT(*) FROM " + scan(rel)).fetchone()[0]
        if failed is None:
            raise duckdb.Error("the check returned NULL, so it cannot pass")
        out["failed"] = int(failed)
        out["total"] = int(total)
    except duckdb.Error as exc:
        out["error"] = str(exc).splitlines()[0][:300]
    print(json.dumps(out))
"""


def build_probe(root: str, checks: Sequence[Check] = CHECKS) -> str:
    spec = {
        "root": root,
        "silver": SILVER,
        "checks": [
            {
                "table": c.table,
                "name": c.name,
                "failed_sql": c.failed_sql,
                "columns": list(c.columns),
                "uses": list(c.uses),
            }
            for c in checks
        ],
    }
    return PROBE.replace("__SPEC__", repr(json.dumps(spec)))


def interpret(lines: Sequence[str], checks: Sequence[Check] = CHECKS) -> list[CheckResult]:
    """Turn the probe's JSON lines into results, in the order of `checks`."""
    by_key = {}
    for line in lines:
        line = line.strip()
        if line.startswith("{"):
            row = json.loads(line)
            by_key[(row["table"], row["name"])] = row
    results = []
    for check in checks:
        table = check.table.split("/")[-1]
        row = by_key.get((check.table, check.name))
        result = CheckResult(table, check.name, "SKIP", check.rule)
        if row is None:
            result.detail = "no result from the probe"
        elif "skip" in row:
            result.detail = row["skip"]
        elif "error" in row:
            result.status = "FAIL"
            result.detail = "query error: " + row["error"]
        else:
            result.failed, result.total = row["failed"], row["total"]
            result.status = "PASS" if row["failed"] == 0 else check.severity
            if result.status != "PASS":
                result.hints = HINTS.get(check.name, [])
        results.append(result)
    return results


SOURCE_LAYERS = re.compile(r"""["'/](landing|bronze|silver|silver_quarantine)/""")


def check_reporting_reads_gold_only(project_root: Path) -> CheckResult:
    """`reporting/` must read Gold tables and dq_audit_results only (assignment §4.5)."""
    result = CheckResult(
        "reporting", "reads_gold_only", "PASS", "reporting/ reads only gold/ and dq/ tables"
    )
    folder = project_root / "reporting"
    if not folder.is_dir():
        result.status, result.detail = "SKIP", "no reporting/ folder"
        return result
    offenders = []
    for path in sorted(folder.rglob("*.py")):
        for number, text in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if SOURCE_LAYERS.search(text) and not text.lstrip().startswith("#"):
                offenders.append(f"{path.relative_to(project_root)}:{number}")
    if offenders:
        result.status = "FAIL"
        result.failed = len(offenders)
        result.detail = "reads a non-Gold layer at " + ", ".join(offenders[:5])
        result.hints = ["Move the logic into a Gold mart and read that instead."]
    return result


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
        counts = f" ({r.failed} of {r.total})" if r.total is not None and r.failed else ""
        note = f" — {r.detail}" if r.detail else ""
        lines.append(f"[{r.status:<4}] {r.table}.{r.name}{counts}: {r.rule}{note}")
        lines.extend(f"         hint: {h}" for h in r.hints)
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
    parser.add_argument(
        "--service", default=DEFAULT_SERVICE, help="compose service that has DuckDB"
    )
    parser.add_argument(
        "--container-lakehouse",
        default=DEFAULT_CONTAINER_LAKEHOUSE,
        help="lakehouse path inside that service",
    )
    parser.add_argument("--json", action="store_true", help="print results as JSON")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    root = args.project_root.resolve()
    results = [check_reporting_reads_gold_only(root)]
    lines, error = run_probe(
        root, args.local, args.lakehouse, args.service, args.container_lakehouse
    )
    if error:
        results.append(CheckResult("gold", "probe", "FAIL", "query the Gold marts", detail=error))
    else:
        results.extend(interpret(lines))
    if args.json:
        print(json.dumps([asdict(r) for r in results], indent=2))
    else:
        print(format_report(results))
    return 1 if any(r.status == "FAIL" for r in results) else 0


if __name__ == "__main__":
    raise SystemExit(main())
