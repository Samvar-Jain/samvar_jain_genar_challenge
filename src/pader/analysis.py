"""Analysis engine: small, pure, deterministic, unit-testable functions.

Every function takes (cases, rows) dataframes with the canonical schema and
returns a structured record:

    {
      "analysis_id": "<name>.v<version>",
      "function": "<name>",
      "version": "<version>",
      "parameters": {...},
      "data": {...},        # JSON-serializable; all numbers already computed here
    }

Grounding rule: the LLM never sees the raw CSV and never computes a count,
percentage, or ranking. Everything numeric is computed here, by Python, first.
"""

from __future__ import annotations

from collections import Counter
from datetime import date

import pandas as pd

from .schema import AGE_BUCKETS, SERIOUSNESS_FLAGS, SEX_LABELS

ANALYSIS_VERSIONS: dict[str, str] = {
    "reporting_period": "1",
    "total_cases": "1",
    "serious_vs_nonserious": "1",
    "seriousness_breakdown": "1",
    "by_age_group": "1",
    "by_sex": "1",
    "by_country": "1",
    "country_field_consistency": "1",
    "top_reactions": "1",
    "top_serious_reactions": "1",
    "outcomes_breakdown": "1",
    "alert_cases_summary": "1",
    "trend_over_time": "1",
    "case_index": "1",
}


def _pct(count: int, total: int) -> float:
    """Percentage rounded to one decimal, computed by Python only."""
    if total == 0:
        return 0.0
    return round(100.0 * count / total, 1)


def _record(name: str, data: dict, parameters: dict | None = None) -> dict:
    return {
        "analysis_id": f"{name}.v{ANALYSIS_VERSIONS[name]}",
        "function": name,
        "version": ANALYSIS_VERSIONS[name],
        "parameters": parameters or {},
        "data": data,
    }


# ---------------------------------------------------------------------------
# Individual analyses
# ---------------------------------------------------------------------------

def reporting_period(cases: pd.DataFrame, rows: pd.DataFrame) -> dict:
    dates = pd.to_datetime(cases["receivedate"], errors="coerce").dropna()
    start = dates.min().date().isoformat()
    end = dates.max().date().isoformat()
    months = (dates.dt.year * 12 + dates.dt.month).nunique()
    return _record("reporting_period", {
        "start": start,
        "end": end,
        "span_days": int((dates.max() - dates.min()).days),
        "distinct_months": int(months),
        "note": "Reporting period computed as the receivedate range in the dataset.",
    })


def total_cases(cases: pd.DataFrame, rows: pd.DataFrame) -> dict:
    return _record("total_cases", {
        "total_cases": int(len(cases)),
        "total_rows": int(len(rows)),
        "note": ("Cases are unique safetyreportid values. Rows are reaction-level: one "
                 "row per distinct reported reaction per case (comma-separated "
                 "reaction cells are exploded), so rows >= cases."),
    })


def serious_vs_nonserious(cases: pd.DataFrame, rows: pd.DataFrame) -> dict:
    n = int(len(cases))
    serious = int(cases["serious"].sum())
    nonserious = n - serious
    return _record("serious_vs_nonserious", {
        "total_cases": n,
        "serious_cases": {"count": serious, "pct": _pct(serious, n)},
        "non_serious_cases": {"count": nonserious, "pct": _pct(nonserious, n)},
    })


def seriousness_breakdown(cases: pd.DataFrame, rows: pd.DataFrame) -> dict:
    n = int(len(cases))
    flags = {}
    for flag in SERIOUSNESS_FLAGS:
        if flag in cases.columns:
            c = int(cases[flag].sum())
            flags[flag] = {"count": c, "pct": _pct(c, n)}
    return _record("seriousness_breakdown", {
        "total_cases": n,
        "flags": flags,
        "note": ("Seriousness sub-flags are independent yes/no flags, not mutually "
                 "exclusive; do not sum them. Percentages are of all cases."),
    })


def by_age_group(cases: pd.DataFrame, rows: pd.DataFrame) -> dict:
    n = int(len(cases))

    def bucket(years):
        if pd.isna(years):
            return "Unknown"
        y = float(years)
        if y < 18:
            return "<18"
        if y < 45:
            return "18-44"
        if y < 65:
            return "45-64"
        if y < 75:
            return "65-74"
        return "75+"

    grouped = cases["onsetage_years"].map(bucket)
    counts = Counter(grouped)
    data = {
        b: {"count": counts.get(b, 0), "pct": _pct(counts.get(b, 0), n)} for b in AGE_BUCKETS
    }
    data["note"] = ("Bucketed from patient onset age converted to years using the "
                    "onset-age unit field (boundaries <18, 18-44, 45-64, 65-74, 75+). "
                    "Unknown = missing onset age, unparseable value, or a missing/"
                    "not-specified unit (no unit is assumed). patient_patientagegroup "
                    "was mostly blank and is not used.")
    return _record("by_age_group", data)


def by_sex(cases: pd.DataFrame, rows: pd.DataFrame) -> dict:
    n = int(len(cases))
    counts = Counter(cases["sex"])
    data = {}
    for code, label in SEX_LABELS.items():
        c = counts.get(code, 0)
        data[label] = {"count": c, "pct": _pct(c, n)}
    return _record("by_sex", data)


def by_country(cases: pd.DataFrame, rows: pd.DataFrame) -> dict:
    n = int(len(cases))
    counts = Counter(cases["occurcountry"])
    # Drop the blank bucket from the listing but keep its count visible below.
    listed = [(k, v) for k, v in counts.items() if k]
    listed.sort(key=lambda kv: -kv[1])
    data = {
        "field_used": "occurcountry",
        "note": ("Country of occurrence (occurcountry) is the primary country field; "
                 "primarysource_reportercountry is secondary and reported separately "
                 "under country_field_consistency."),
        "total_cases": n,
        "countries": [
            {"country": k, "count": v, "pct": _pct(v, n)} for k, v in listed
        ],
    }
    blank = counts.get("", 0)
    if blank:
        data["countries_unknown_count"] = blank
    return _record("by_country", data)


def country_field_consistency(cases: pd.DataFrame, rows: pd.DataFrame) -> dict:
    n = int(len(cases))
    mismatched = cases[
        (cases["occurcountry"] != "") & (cases["reportercountry"] != "")
        & (cases["occurcountry"] != cases["reportercountry"])
    ]
    return _record("country_field_consistency", {
        "field_used": "occurcountry",
        "mismatch_count": int(len(mismatched)),
        "mismatch_pct": _pct(int(len(mismatched)), n),
        "note": ("occurcountry vs primarysource_reportercountry differ on these cases; "
                 "treated as a data-quality note, not a correction."),
    })


def _top_terms(counts: Counter, n: int) -> list[tuple[str, int]]:
    """Top-n terms by count, ties broken alphabetically for determinism."""
    return sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:n]


def _top_reactions(rows: pd.DataFrame, n: int) -> list[dict]:
    counts = Counter(rows["pt"])
    total = sum(counts.values())
    return [
        {"term": term, "count": c, "pct": _pct(c, total)}
        for term, c in _top_terms(counts, n)
    ]


def top_reactions(cases: pd.DataFrame, rows: pd.DataFrame, n: int = 10) -> dict:
    counts = Counter(rows["pt"])
    total = sum(counts.values())
    data = {
        "level": "reaction-level (one row per distinct reported reaction per case; multi-reaction cells exploded)",
        "total_reaction_rows": int(total),
        "reactions": _top_reactions(rows, n),
    }
    return _record("top_reactions", data, parameters={"n": n})


def top_serious_reactions(cases: pd.DataFrame, rows: pd.DataFrame, n: int = 10) -> dict:
    serious_ids = set(cases.loc[cases["serious"], "safetyreportid"])
    srows = rows[rows["safetyreportid"].isin(serious_ids)]
    counts = Counter(srows["pt"])
    total = sum(counts.values())
    data = {
        "level": "reaction-level (one row per distinct reported reaction per case), restricted to serious cases",
        "serious_cases": int(len(serious_ids)),
        "serious_reaction_rows": int(total),
        "reactions": [
            {"term": term, "count": c, "pct": _pct(c, total)}
            for term, c in _top_terms(counts, n)
        ],
    }
    return _record("top_serious_reactions", data, parameters={"n": n})


def outcomes_breakdown(cases: pd.DataFrame, rows: pd.DataFrame) -> dict:
    counts = Counter(rows["outcome"])
    total = sum(counts.values())
    data = {
        "level": "reaction-level",
        "total_reaction_rows": int(total),
        "outcomes": [
            {"outcome": k, "count": v, "pct": _pct(v, total)} for k, v in counts.most_common()
        ],
        "note": ("Outcomes are paired positionally to reactions from the comma-"
                 "separated outcome cell; reactions without a paired outcome are "
                 "recorded as Unknown. Repeated tokens (e.g. 'unknown,unknown') "
                 "count once per reaction they annotate."),
    }
    return _record("outcomes_breakdown", data)


def alert_cases_summary(cases: pd.DataFrame, rows: pd.DataFrame) -> dict:
    n = int(len(cases))
    col = "fulfillexpeditecriteria"
    if col not in cases.columns:
        return _record("alert_cases_summary", {
            "available": False,
            "note": "fulfillexpeditecriteria column not present; 15-day alert analysis unavailable.",
        })
    c = int(cases[col].sum())
    return _record("alert_cases_summary", {
        "available": True,
        "field": col,
        "total_cases": n,
        "alert_cases": {"count": c, "pct": _pct(c, n)},
        "note": ("Cases meeting fulfillexpeditecriteria ('15-day alert'). In this dataset "
                 "this population largely overlaps the serious population."),
    })


def trend_over_time(cases: pd.DataFrame, rows: pd.DataFrame, n: int = 2) -> dict:
    dates = pd.to_datetime(cases["receivedate"], errors="coerce")
    month = dates.dt.to_period("M").astype(str)
    monthly = month.value_counts().sort_index()
    series = [
        {"month": m, "cases": int(c)} for m, c in monthly.items()
    ]

    # Monthly reaction-level volume for the top-n reactions overall.
    counts = Counter(rows["pt"])
    top = [t for t, _ in _top_terms(counts, n)]
    rdates = pd.to_datetime(rows["receivedate"], errors="coerce")
    rmonth = rdates.dt.to_period("M").astype(str)
    reaction_series = []
    for term in top:
        mask = rows["pt"] == term
        sub = rmonth[mask]
        per_month = sub.value_counts().sort_index()
        reaction_series.append({
            "reaction": term,
            "months": [{"month": m, "count": int(c)} for m, c in per_month.items()],
        })

    return _record("trend_over_time", {
        "level": "case-level monthly volume by receivedate; reaction series at reaction level",
        "monthly_cases": series,
        "top_reaction_monthly": reaction_series,
    }, parameters={"n": n})


def case_index(cases: pd.DataFrame, rows: pd.DataFrame) -> dict:
    index = []
    for _, row in cases.sort_values("receivedate", na_position="last").iterrows():
        index.append({
            "id": row["safetyreportid"],
            "reactions": list(row["reactions"]),
            "serious": bool(row["serious"]),
            "receivedate": row["receivedate"].isoformat() if pd.notna(row["receivedate"]) else None,
            "country": row["occurcountry"],
            "outcome": list(row["outcomes"]),
        })
    return _record("case_index", {
        "total_cases": int(len(index)),
        "note": "One entry per unique safetyreportid, sorted by receivedate.",
        "cases": index,
    })


# ---------------------------------------------------------------------------
# Registry
# ---------------------------------------------------------------------------

ANALYSIS_REGISTRY: dict[str, object] = {
    "reporting_period": reporting_period,
    "total_cases": total_cases,
    "serious_vs_nonserious": serious_vs_nonserious,
    "seriousness_breakdown": seriousness_breakdown,
    "by_age_group": by_age_group,
    "by_sex": by_sex,
    "by_country": by_country,
    "country_field_consistency": country_field_consistency,
    "top_reactions": top_reactions,
    "top_serious_reactions": top_serious_reactions,
    "outcomes_breakdown": outcomes_breakdown,
    "alert_cases_summary": alert_cases_summary,
    "trend_over_time": trend_over_time,
    "case_index": case_index,
}

# Default parameters applied at analyze time (Version 1 will allow per-report-type overrides).
DEFAULT_ANALYSIS_PARAMS: dict[str, dict] = {
    "top_reactions": {"n": 10},
    "top_serious_reactions": {"n": 10},
    "trend_over_time": {"n": 2},
}

# Analyses that run by default in the analyze step (order matters for stable ids).
DEFAULT_ANALYSIS_ORDER = [
    "reporting_period",
    "total_cases",
    "serious_vs_nonserious",
    "seriousness_breakdown",
    "by_age_group",
    "by_sex",
    "by_country",
    "country_field_consistency",
    "top_reactions",
    "top_serious_reactions",
    "outcomes_breakdown",
    "alert_cases_summary",
    "trend_over_time",
    "case_index",
]


def run_analysis(name: str, cases: pd.DataFrame, rows: pd.DataFrame) -> dict:
    """Run one registered analysis with its default parameters."""
    if name not in ANALYSIS_REGISTRY:
        raise KeyError(f"unknown analysis: {name}")
    fn = ANALYSIS_REGISTRY[name]
    params = DEFAULT_ANALYSIS_PARAMS.get(name, {})
    return fn(cases, rows, **params)


def run_all_analyses(cases: pd.DataFrame, rows: pd.DataFrame) -> list[dict]:
    return [run_analysis(name, cases, rows) for name in DEFAULT_ANALYSIS_ORDER]
