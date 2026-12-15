#!/usr/bin/env python3
"""Read-only target-leakage audit of a churn feature table exported as CSV.

Reads rows from a file or stdin, checks the cut-off, label window and features,
and reports PASS / WARN / FAIL / SKIP per check. With `--baseline`, it also
compares the same snapshot before and after later data arrived: features must not
change. With `--test`, it checks that a later test snapshot is a fair out-of-time
test of the training rows. It never connects to the lakehouse and never writes
files. Only keys, dates and column names are printed, never feature values.
"""

from __future__ import annotations

import argparse
import csv
import io
import itertools
import json
import math
import sys
from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import asdict, dataclass, field
from datetime import date, timedelta
from pathlib import Path
from statistics import median
from typing import Any

KEY = ("emp_id", "snapshot_wave")
SNAPSHOT_COLUMNS = ("snapshot_wave", "cutoff_date")  # what identifies one snapshot
LABEL = "churned_within_quarter"
CUTOFF, AS_OF = "cutoff_date", "as_of_date"
HORIZON_END, OBSERVED = "label_horizon_end", "label_observed"
PEERS = ("department", "seniority_level")
# Counts that grow with the days before the cut-off: not comparable between two cut-offs.
HISTORY_COUNTS = ("days_worked", "weekend_days_worked", "total_hours")
# Columns that hold or reveal the outcome, or a change after the cut-off.
FORBIDDEN = (
    LABEL,
    "churn_type",
    HORIZON_END,
    OBSERVED,
    "termination_date",
    "departure_date",
    "departure_type",
    "is_active",
    "is_current",
    "valid_to",
)
NOT_FEATURES = frozenset({*KEY, CUTOFF, AS_OF, *FORBIDDEN})

MAX_EXAMPLES = 5
MIN_CLASS_SIZE = 10  # fewer leavers or stayers than this separate by chance
PEER_TOLERANCE = 0.005
_NULL_TOKENS = frozenset({"", "null", "none", "nan", "nat", "<na>"})
_BOOLEANS = {"true": 1.0, "t": 1.0, "false": 0.0, "f": 0.0}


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
class Row:
    """One parsed table row. `values` holds the cleaned text of every column."""

    emp: str
    wave: str
    label: int | None
    cutoff: date | None
    as_of: date | None
    horizon_end: date | None
    observed: bool | None
    values: dict[str, str | None]

    @property
    def key(self) -> tuple[str, str]:
        return self.emp, self.wave

    @property
    def name(self) -> str:
        return f"{self.emp} / {_describe(self.wave)}"


def _describe(snapshot: str) -> str:
    """`wave 1`, or `cut-off 2026-04-21` for a table with one snapshot per cut-off."""
    return f"cut-off {snapshot}" if "-" in snapshot else f"wave {snapshot}"


def _clean(value: str | None) -> str | None:
    text = (value or "").strip()
    return None if text.lower() in _NULL_TOKENS else text


def _number(text: str | None) -> float | None:
    """Return a finite number (booleans count as 0 and 1), or None."""
    if text is None:
        return None
    if text.lower() in _BOOLEANS:
        return _BOOLEANS[text.lower()]
    try:
        value = float(text)
    except ValueError:
        return None
    return value if math.isfinite(value) else None


def _parse_date(text: str | None) -> date | None:
    """Parse `YYYY-MM-DD`, also accepting a midnight time part added by an export tool."""
    if text is None:
        return None
    day, _, time_part = text.replace("T", " ").partition(" ")
    if time_part.strip("0:.Z+"):
        raise ValueError(f"not a whole day: {text!r}")
    return date.fromisoformat(day)


def _parse_flag(text: str | None, column: str) -> int | None:
    if text is None:
        return None
    value = _number(text)
    if value is None or value not in (0.0, 1.0):
        raise ValueError(f"{column} is not 0, 1 or NULL")
    return int(value)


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


def read_rows(handle: Iterable[str], snapshot: str = "snapshot_wave") -> list[dict[str, str]]:
    """Read CSV rows and verify the columns every check needs."""
    reader = csv.DictReader(_skip_preamble(handle, ("emp_id", snapshot, LABEL)))
    columns = reader.fieldnames or []
    if not columns:
        raise AuditInputError(
            "the input is empty; the table is probably not built yet, or the export failed"
        )
    missing = [name for name in ("emp_id", snapshot, LABEL) if name not in columns]
    if missing:
        raise AuditInputError(f"missing required column(s): {', '.join(missing)}")
    rows = list(reader)
    if not rows:
        raise AuditInputError("the export has a header but no rows")
    return rows


def parse_rows(
    raw_rows: Sequence[dict[str, str]], snapshot: str = "snapshot_wave"
) -> tuple[list[Row], list[str]]:
    """Return parsed rows plus a message for every row that cannot be parsed.

    `snapshot` is the column that tells snapshots apart: `snapshot_wave`, or `cutoff_date` for a
    table with one snapshot per cut-off date.
    """
    rows: list[Row] = []
    problems: list[str] = []
    for number, raw in enumerate(raw_rows, start=2):  # line 1 is the header
        label = f"line {number} (emp_id={_clean(raw['emp_id'])})"
        # DictReader stores extra cells under None and fills missing ones with None.
        if None in raw or None in raw.values():
            problems.append(f"{label}: wrong number of columns")
            continue
        values = {column: _clean(text) for column, text in raw.items()}
        emp, wave = values["emp_id"], values[snapshot]
        if emp is None or wave is None:
            problems.append(f"{label}: NULL emp_id or {snapshot}")
            continue
        wave_number = _number(wave)
        if wave_number is not None and wave_number.is_integer():
            wave = str(int(wave_number))  # pandas may write 1 as 1.0
        elif snapshot == CUTOFF:
            day = _parse_date(wave)
            wave = wave if day is None else day.isoformat()
        try:
            observed = _parse_flag(values.get(OBSERVED), OBSERVED)
            rows.append(
                Row(
                    emp=emp,
                    wave=wave,
                    label=_parse_flag(values[LABEL], LABEL),
                    cutoff=_parse_date(values.get(CUTOFF)),
                    as_of=_parse_date(values.get(AS_OF)),
                    horizon_end=_parse_date(values.get(HORIZON_END)),
                    observed=None if observed is None else bool(observed),
                    values=values,
                )
            )
        except ValueError as exc:
            problems.append(f"{label}: {exc}")
    return rows, problems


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


def _missing(columns: Iterable[str], *needed: str) -> str | None:
    """Return a SKIP reason when a needed column is not in the export."""
    absent = sorted(set(needed) - set(columns))
    return f"Not in the export: {', '.join(absent)}." if absent else None


def _check_key(rows: Sequence[Row], baseline: Sequence[Row] = ()) -> CheckResult:
    """Also checks the baseline: a duplicate there would look like a changed feature."""
    offenders = []
    for source, prefix in ((rows, ""), (baseline, "baseline ")):
        counts = Counter(row.name for row in source)
        offenders += [f"{prefix}{name}: {n} rows" for name, n in sorted(counts.items()) if n > 1]
    return _result(
        "unique_snapshot_key",
        offenders,
        "One row per employee and snapshot.",
        "employee(s) appear more than once in a snapshot.",
    )


def _check_cutoff(rows: Sequence[Row], columns: Iterable[str]) -> CheckResult:
    name = "cutoff_is_consistent"
    if reason := _missing(columns, CUTOFF, AS_OF):
        return CheckResult(name, "SKIP", reason)
    offenders = []
    anchors: dict[str, set[tuple[date, date]]] = defaultdict(set)
    for row in rows:
        if row.cutoff is None or row.as_of is None:
            offenders.append(f"{row.name}: NULL {CUTOFF} or {AS_OF}")
        elif row.as_of >= row.cutoff:
            offenders.append(f"{row.name}: as-of {row.as_of} is not before {row.cutoff}")
        else:
            anchors[row.wave].add((row.cutoff, row.as_of))
    offenders += [
        f"{_describe(wave)}: {len(dates)} different cut-off or as-of dates"
        for wave, dates in sorted(anchors.items())
        if len(dates) > 1
    ]
    found = ", ".join(
        _describe(wave) if wave == cutoff.isoformat() else f"{_describe(wave)} = {cutoff}"
        for wave, dates in sorted(anchors.items())
        for cutoff, _ in sorted(dates)
    )
    return _result(
        name, offenders, f"One cut-off per snapshot: {found}.", "cut-off problem(s) found."
    )


def _check_label_window(
    rows: Sequence[Row], columns: Iterable[str], horizon_days: int
) -> CheckResult:
    name = "label_window_is_future"
    if reason := _missing(columns, CUTOFF, HORIZON_END):
        return CheckResult(name, "SKIP", reason)
    offenders = []
    for row in rows:
        expected = None if row.cutoff is None else row.cutoff + timedelta(days=horizon_days - 1)
        if expected is None or row.horizon_end != expected:
            offenders.append(f"{row.name}: ends {row.horizon_end}, expected {expected}")
    return _result(
        name,
        offenders,
        f"Every label window is the {horizon_days} days from the cut-off.",
        f"row(s) whose label window is not the {horizon_days} days from the cut-off.",
    )


def _check_observed(rows: Sequence[Row], columns: Iterable[str]) -> CheckResult:
    name = "unobserved_is_not_stayed"
    if reason := _missing(columns, OBSERVED):
        return CheckResult(name, "SKIP", reason)
    offenders = []
    for row in rows:
        if row.observed is None:
            offenders.append(f"{row.name}: NULL {OBSERVED}")
        elif row.label == 0 and not row.observed:
            offenders.append(f"{row.name}: label 0 before the window is over")
        elif row.label is None and row.observed:
            offenders.append(f"{row.name}: no label although the window is over")
    counts = Counter(row.label for row in rows)
    return _result(
        name,
        offenders,
        f"Labels: {counts[1]} left, {counts[0]} stayed, {counts[None]} not known yet.",
        "row(s) whose label and label_observed disagree.",
    )


def _check_window(rows: Sequence[Row], columns: Iterable[str], data_start: date) -> CheckResult:
    """Compare features with the most that fits between the first data date and the as-of date."""
    name = "features_fit_the_window"
    if reason := _missing(columns, AS_OF):
        return CheckResult(name, "SKIP", reason)
    available = set(columns)
    bounded = [
        column
        for column in ("days_worked", "weekend_days_worked", "total_hours")
        if column in available
    ]
    ages = [column for column in ("tenure_years", "months_since_promotion") if column in available]
    if not bounded and not ages:
        return CheckResult(name, "SKIP", "No timesheet, tenure or promotion column in the export.")
    limits: dict[date, dict[str, int]] = {}
    offenders = []
    for row in rows:
        if row.as_of is None:
            continue  # reported by cutoff_is_consistent
        if row.as_of not in limits:
            length = max((row.as_of - data_start).days + 1, 0)
            window = [data_start + timedelta(days=offset) for offset in range(length)]
            limits[row.as_of] = {
                "days_worked": length,
                "weekend_days_worked": sum(day.weekday() >= 5 for day in window),
                "total_hours": 24 * length,
            }
        for column in bounded:
            value, most = _number(row.values[column]), limits[row.as_of][column]
            if value is not None and value > most:
                offenders.append(f"{row.name}: {column} is more than {most}")
        for column in ages:
            value = _number(row.values[column])
            if value is not None and value < 0:
                offenders.append(f"{row.name}: {column} is negative, so its date is in the future")
    return _result(
        name,
        offenders,
        f"{', '.join([*bounded, *ages])} fit the days from {data_start} to the as-of date.",
        "value(s) that cannot come from before the cut-off.",
    )


def _check_peers(rows: Sequence[Row], columns: Iterable[str]) -> CheckResult:
    """The median ratio of a peer group is 1 when the group was its own reference."""
    name = "peer_median_is_point_in_time"
    if reason := _missing(columns, "compa_ratio", *PEERS):
        return CheckResult(name, "SKIP", reason)
    groups: dict[tuple[str, ...], list[float]] = defaultdict(list)
    for row in rows:
        ratio = _number(row.values["compa_ratio"])
        if ratio is not None:
            groups[(row.wave, *(str(row.values[column]) for column in PEERS))].append(ratio)
    if not groups:
        return CheckResult(name, "SKIP", "Every compa_ratio is NULL.")
    offenders = [
        f"{_describe(wave)}, {' / '.join(peers)} ({len(ratios)} employees)"
        for (wave, *peers), ratios in sorted(groups.items())
        if abs(median(ratios) - 1) > PEER_TOLERANCE
    ]
    return _result(
        name,
        offenders,
        f"The median compa_ratio is 1 in all {len(groups)} peer groups.",
        "peer group(s) whose median compa_ratio is not 1; other peers or dates were used.",
        severity="WARN",
    )


def _comes_from(feature: str, column: str) -> bool:
    """True for the column itself and for encoded forms such as `churn_type_voluntary`."""
    return feature.lower() == column or feature.lower().startswith(f"{column}_")


def _check_model_inputs(
    features: Sequence[str] | None, columns: Iterable[str]
) -> list[CheckResult]:
    names = ("forbidden_features", "features_are_traceable")
    if not features:
        reason = "Pass --features with the inputs of your model."
        return [CheckResult(name, "SKIP", reason) for name in names]
    forbidden = [f for f in features if any(_comes_from(f, column) for column in FORBIDDEN)]
    usable = [column for column in columns if column not in NOT_FEATURES]
    unclear = []
    for feature in features:
        if feature in forbidden:
            continue
        if feature.lower() in KEY:
            unclear.append(f"{feature}: identifies a row")
        elif not any(_comes_from(feature, column) for column in usable):
            unclear.append(f"{feature}: not a feature column of this table")
    return [
        _result(
            names[0],
            forbidden,
            f"None of the {len(features)} model inputs comes from the outcome.",
            "model input(s) hold or reveal the outcome.",
        ),
        _result(
            names[1],
            unclear,
            "Every model input comes from a feature column of this table.",
            "model input(s) to explain: an ID, or data from somewhere else.",
            severity="WARN",
        ),
    ]


def separation(values: Sequence[float], labels: Sequence[int]) -> float:
    """ROC-AUC of one column, direction ignored: 0.5 = no signal, 1.0 = separates perfectly."""
    by_value: dict[float, list[int]] = defaultdict(lambda: [0, 0])
    for value, label in zip(values, labels, strict=True):
        by_value[value][label] += 1
    negatives, positives = labels.count(0), labels.count(1)
    if not negatives or not positives:
        return 0.5
    below = 0
    wins = 0.0
    for value in sorted(by_value):
        stayed, left = by_value[value]
        wins += left * (below + stayed / 2)
        below += stayed
    auc = wins / (negatives * positives)
    return max(auc, 1 - auc)


def _check_proxy(rows: Sequence[Row], columns: Iterable[str], limit: float) -> CheckResult:
    name = "no_label_proxy"
    known = [(row, row.label) for row in rows if row.label is not None]
    labels = [label for _, label in known]
    if min(labels.count(0), labels.count(1)) < MIN_CLASS_SIZE:
        return CheckResult(
            name,
            "SKIP",
            f"Needs {MIN_CLASS_SIZE} leavers and stayers with a known label; "
            f"found {labels.count(1)} and {labels.count(0)}.",
        )
    offenders = []
    checked = 0
    for column in columns:
        if column in NOT_FEATURES or column.startswith("_"):
            continue
        checked += 1
        texts = [row.values[column] for row, _ in known]
        score = separation([float(text is None) for text in texts], labels)
        if score >= limit:
            offenders.append(f"{column} being NULL: {score:.2f}")
        present = [
            (value, label)
            for text, label in zip(texts, labels, strict=True)
            if (value := _number(text)) is not None
        ]
        if len(present) != sum(text is not None for text in texts):
            continue  # a text column
        present_labels = [label for _, label in present]
        if min(present_labels.count(0), present_labels.count(1)) < MIN_CLASS_SIZE:
            continue
        score = separation([value for value, _ in present], present_labels)
        if score >= limit:
            offenders.append(f"{column}: {score:.2f}")
    return _result(
        name,
        offenders,
        f"None of {checked} columns alone reaches an AUC of {limit:g}.",
        f"column signal(s) reach an AUC of {limit:g} alone; find out when the value was known.",
        severity="WARN",
    )


def _same(before: str | None, after: str | None) -> bool:
    if before == after:
        return True
    old, new = _number(before), _number(after)
    return old is not None and new is not None and math.isclose(old, new, abs_tol=1e-6)


def compare(
    baseline: Sequence[Row],
    rows: Sequence[Row],
    baseline_columns: Iterable[str],
    columns: Iterable[str],
) -> list[CheckResult]:
    """Compare a snapshot with an earlier export of it. Only labels may change."""
    names = ("same_cutoff", "population_is_frozen", "features_are_frozen", "labels_only_get_filled")
    before = {row.key: row for row in baseline}
    after = {row.key: row for row in rows}
    shared = {row.wave for row in baseline} & {row.wave for row in rows}
    if not shared:
        return [CheckResult(name, "SKIP", "No snapshot is in both exports.") for name in names]

    def cutoffs(source: Sequence[Row], wave: str) -> set[date | None]:
        return {row.cutoff for row in source if row.wave == wave}

    moved = sorted(wave for wave in shared if cutoffs(baseline, wave) != cutoffs(rows, wave))
    same_cutoff = _result(
        names[0],
        [_describe(wave) for wave in moved],
        f"Same cut-off in both exports ({len(shared)} snapshot(s)).",
        "snapshot(s) whose cut-off moved; they are left out of the checks below. "
        "Was the wave complete in the baseline?",
    )
    waves = shared - set(moved)
    if not waves:
        reason = "No snapshot has the same cut-off in both exports."
        return [same_cutoff, *(CheckResult(name, "SKIP", reason) for name in names[1:])]

    old_keys = {key for key in before if key[1] in waves}
    new_keys = {key for key in after if key[1] in waves}
    both = sorted(old_keys & new_keys)
    population = [f"{before[key].name}: gone" for key in sorted(old_keys - new_keys)]
    population += [f"{after[key].name}: new" for key in sorted(new_keys - old_keys)]

    known_before = set(baseline_columns)
    features = [
        column
        for column in columns
        if column in known_before and column not in NOT_FEATURES and not column.startswith("_")
    ]
    changed = []
    for column in features:
        hits = [k for k in both if not _same(before[k].values[column], after[k].values[column])]
        if hits:
            changed.append(f"{column}: {len(hits)} employee(s), e.g. {after[hits[0]].name}")
    relabeled = [
        after[key].name
        for key in both
        if before[key].label is not None and before[key].label != after[key].label
    ]
    if features and both:
        frozen = _result(
            names[2],
            changed,
            f"{len(features)} features are unchanged for {len(both)} rows.",
            "feature(s) changed after later data arrived.",
        )
    else:
        frozen = CheckResult(names[2], "SKIP", "No shared feature column or employee.")
    return [
        same_cutoff,
        _result(
            names[1],
            population,
            f"The same {len(both)} rows are in both exports.",
            "row(s) entered or left the snapshot.",
        ),
        frozen,
        _result(
            names[3],
            relabeled,
            "No known label changed.",
            "known label(s) changed; check for a corrected termination date.",
            severity="WARN",
        ),
    ]


def _window_days(rows: Sequence[Row]) -> set[int]:
    return {
        (row.horizon_end - row.cutoff).days + 1
        for row in rows
        if row.cutoff is not None and row.horizon_end is not None
    }


def compare_test(
    train: Sequence[Row],
    test: Sequence[Row],
    train_columns: Iterable[str],
    test_columns: Iterable[str],
    features: Sequence[str] | None,
) -> list[CheckResult]:
    """Check that a later snapshot is a fair out-of-time test of the training rows."""
    names = (
        "test_after_training_labels",
        "same_label_window",
        "test_has_model_inputs",
        "features_comparable_over_time",
    )
    results: list[CheckResult] = []

    label_ends = [row.horizon_end for row in train if row.horizon_end is not None]
    cutoffs = [row.cutoff for row in test if row.cutoff is not None]
    if not label_ends or not cutoffs:
        reason = f"Needs {HORIZON_END} in the training rows and {CUTOFF} in the test rows."
        results.append(CheckResult(names[0], "SKIP", reason))
    else:
        known, start = max(label_ends), min(cutoffs)
        early = sorted({row.cutoff for row in test if row.cutoff and row.cutoff <= known})
        results.append(
            _result(
                names[0],
                [f"test cut-off {day} is not after {known}" for day in early],
                f"The test starts on {start}, after the last training label ({known}).",
                "test cut-off(s) on or before the last day of a training label window, so the "
                "model learned from departures after the test's prediction date.",
            )
        )

    train_days, test_days = _window_days(train), _window_days(test)
    if not train_days or not test_days:
        reason = f"Needs {CUTOFF} and {HORIZON_END} in both exports."
        results.append(CheckResult(names[1], "SKIP", reason))
    else:
        days = ", ".join(str(n) for n in sorted(train_days))
        results.append(
            _result(
                names[1],
                [
                    f"training {days} days, test {n} days"
                    for n in sorted(test_days)
                    if train_days != {n}
                ],
                f"Training and test labels both cover {days} days.",
                "label window(s) of another length: the share of leavers and the average "
                "precision are not comparable; ROC-AUC still is.",
                severity="WARN",
            )
        )

    if not features:
        reason = "Pass --features with the inputs of your model."
        return [*results, *(CheckResult(name, "SKIP", reason) for name in names[2:])]
    in_train, in_test = set(train_columns), set(test_columns)
    results.append(
        _result(
            names[2],
            [f for f in features if f in in_train and f not in in_test],
            "Every model input that is a column of the training export is in the test export.",
            "model input(s) missing from the test export.",
        )
    )
    as_of = {row.as_of for row in (*train, *test) if row.as_of is not None}
    counts = [f for f in features if f.lower() in HISTORY_COUNTS]
    if len(as_of) < 2:
        results.append(CheckResult(names[3], "SKIP", "All rows have the same as-of date."))
    else:
        results.append(
            _result(
                names[3],
                [f"{f}: grows with the days before the as-of date" for f in counts],
                f"No model input is a count that grows with the {len(as_of)} as-of dates.",
                "model input(s) whose size depends on the as-of date; use a share or a "
                "daily average.",
                severity="WARN",
            )
        )
    return results


def audit(
    raw_rows: Sequence[dict[str, str]],
    *,
    baseline: Sequence[dict[str, str]] | None = None,
    test: Sequence[dict[str, str]] | None = None,
    features: Sequence[str] | None = None,
    snapshot: str = "snapshot_wave",
    horizon_days: int = 90,
    data_start: date = date(2026, 1, 1),
    max_auc: float = 0.9,
) -> list[CheckResult]:
    """Run every leakage check on exported rows."""
    rows, problems = parse_rows(raw_rows, snapshot)
    columns = [column for column in raw_rows[0] if column is not None]
    old_rows: list[Row] = []
    if baseline is not None:
        old_rows, old_problems = parse_rows(baseline, snapshot)
        problems += [f"baseline {problem}" for problem in old_problems]
    test_rows: list[Row] = []
    if test is not None:
        test_snapshot = CUTOFF if CUTOFF in test[0] else "snapshot_wave"
        test_rows, test_problems = parse_rows(test, test_snapshot)
        problems += [f"test {problem}" for problem in test_problems]
    parsed = len(rows) + len(old_rows) + len(test_rows)
    results = [
        _result(
            "parseable_rows",
            problems,
            f"All {parsed} rows have a key and valid dates and labels.",
            "row(s) could not be parsed and are left out of the checks below.",
        )
    ]
    if not rows:
        return results
    results += [
        _check_key(rows, old_rows),
        _check_cutoff(rows, columns),
        _check_label_window(rows, columns, horizon_days),
        _check_observed(rows, columns),
        _check_window(rows, columns, data_start),
        _check_peers(rows, columns),
        *_check_model_inputs(features, columns),
        _check_proxy(rows, columns, max_auc),
    ]
    if baseline is not None:
        old_columns = [column for column in baseline[0] if column is not None]
        results += compare(old_rows, rows, old_columns, columns)
    if test is not None:
        test_columns = [column for column in test[0] if column is not None]
        results += compare_test(rows, test_rows, columns, test_columns, features)
    return results


def _day(value: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("use YYYY-MM-DD") from exc


def _horizon(value: str) -> int:
    if not value.isdigit() or int(value) < 1:
        raise argparse.ArgumentTypeError("use a whole number of days, at least 1")
    return int(value)


def _auc(value: str) -> float:
    number = _number(value)
    if number is None or not 0.5 < number <= 1:
        raise argparse.ArgumentTypeError("use a number above 0.5, up to 1")
    return number


def build_parser() -> argparse.ArgumentParser:
    """Create the CLI argument parser."""
    parser = argparse.ArgumentParser(
        description="Audit a churn feature table exported as CSV for target leakage (read-only)."
    )
    parser.add_argument("--csv", default="-", help="CSV export to read, or `-` for stdin.")
    parser.add_argument(
        "--baseline", type=Path, help="Earlier CSV export of the same snapshot to compare with."
    )
    parser.add_argument(
        "--test",
        type=Path,
        help="CSV export of a later test snapshot; checks that it is a fair out-of-time test.",
    )
    parser.add_argument(
        "--snapshot-column",
        choices=SNAPSHOT_COLUMNS,
        default="snapshot_wave",
        help="Column that tells snapshots apart: cutoff_date for a table of later snapshots.",
    )
    parser.add_argument("--features", help="Comma-separated inputs of your model.")
    parser.add_argument(
        "--horizon-days", type=_horizon, default=90, help="Length of the label window (default 90)."
    )
    parser.add_argument(
        "--data-start",
        type=_day,
        default=date(2026, 1, 1),
        help="First date with timesheets (default 2026-01-01).",
    )
    parser.add_argument(
        "--max-auc",
        type=_auc,
        default=0.9,
        help="Warn when one column alone reaches this ROC-AUC (default 0.9).",
    )
    parser.add_argument("--json", action="store_true", help="Print JSON instead of plain text.")
    return parser


def _load(data: bytes, snapshot: str = "snapshot_wave") -> list[dict[str, str]]:
    # PowerShell 5 writes UTF-16 with `>`, and may prepend a BOM when piping.
    utf16 = data.startswith((b"\xff\xfe", b"\xfe\xff"))
    text = data.decode("utf-16" if utf16 else "utf-8-sig")
    return read_rows(io.StringIO(text, newline=""), snapshot)


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint: 0 = no FAIL, 1 = at least one FAIL, 2 = input not auditable."""
    args = build_parser().parse_args(argv)
    source = "the export"
    try:
        data = sys.stdin.buffer.read() if args.csv == "-" else Path(args.csv).read_bytes()
        rows = _load(data, args.snapshot_column)
        source = "the baseline"
        baseline = (
            None
            if args.baseline is None
            else _load(args.baseline.read_bytes(), args.snapshot_column)
        )
        source = "the test export"
        test = None if args.test is None else _load(args.test.read_bytes(), "emp_id")
    except (AuditInputError, OSError, UnicodeDecodeError, csv.Error) as exc:
        print(f"Cannot audit {source}: {exc}", file=sys.stderr)
        return 2

    results = audit(
        rows,
        baseline=baseline,
        test=test,
        snapshot=args.snapshot_column,
        features=[name.strip() for name in (args.features or "").split(",") if name.strip()],
        horizon_days=args.horizon_days,
        data_start=args.data_start,
        max_auc=args.max_auc,
    )
    if args.json:
        print(json.dumps({"rows": len(rows), "results": [asdict(r) for r in results]}, indent=2))
    else:
        print(f"Leakage Audit Report ({len(rows)} rows)")
        for item in results:
            print(f"[{item.status}] {item.name}: {item.summary}")
            examples = item.details.get("examples", [])
            for example in examples:
                print(f"       - {example}")
            if (hidden := item.details.get("count", 0) - len(examples)) > 0:
                print(f"       - ... and {hidden} more")
    return 1 if any(item.status == "FAIL" for item in results) else 0


if __name__ == "__main__":
    raise SystemExit(main())
