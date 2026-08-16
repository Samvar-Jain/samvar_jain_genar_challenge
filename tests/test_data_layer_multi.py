"""Tests for the real-dataset format (XLSX-style values).

Covers the quirks the real Bisoprolol file has that the original FAERS-style
fixture did not: lowercase word values ('serious'/'not serious', 'yes'/'no',
'female'/'male'), numeric YYYYMMDD receivedates, comma-separated multi-value
reaction/outcome cells, and follow-up versions of the same case (rows that
differ only by safetyreportversion).
"""

from __future__ import annotations

from pathlib import Path

import pytest

from pader.analysis import run_analysis
from pader.data_layer import load_csv

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture(scope="module")
def dataset():
    return load_csv(FIXTURES / "sample_icsr_multi.csv")


def test_word_values_coerced(dataset):
    by_id = {r["safetyreportid"]: r for _, r in dataset.cases.iterrows()}
    assert by_id["CASE-A"]["serious"] is True
    assert by_id["CASE-B"]["serious"] is False  # 'not serious'
    assert by_id["CASE-C"]["serious"] is True
    assert set(dataset.cases["sex"]) == {"M", "F"}
    assert by_id["CASE-A"]["sex"] == "M"  # 'male'
    assert by_id["CASE-B"]["sex"] == "F"  # 'female'


def test_receivedate_numeric_yyyymmdd(dataset):
    e = dataset.cases[dataset.cases["safetyreportid"] == "CASE-E"].iloc[0]
    # Follow-up (version 2) row's receivedate wins for case-level attributes.
    assert e["receivedate"].isoformat() == "2025-10-05"


def test_version_dedupe_picks_latest(dataset):
    a = dataset.cases[dataset.cases["safetyreportid"] == "CASE-A"].iloc[0]
    assert a["safetyreportversion"] == 2
    assert a["reactions"] == ["Acute kidney injury", "Bradycardia"]


def test_multi_value_cells_exploded(dataset):
    assert len(dataset.rows) == 8  # distinct (case, reaction) pairs
    assert len(dataset.cases) == 5
    e = dataset.cases[dataset.cases["safetyreportid"] == "CASE-E"].iloc[0]
    assert e["reactions"] == ["Hypotension", "Syncope"]


def test_outcome_positional_pairing(dataset):
    a = dataset.rows[dataset.rows["safetyreportid"] == "CASE-A"].sort_values("pt")
    by_pt = dict(zip(a["pt"], a["outcome"]))
    assert by_pt["Acute kidney injury"] == "Recovered/resolved"
    assert by_pt["Bradycardia"] == "Unknown"  # paired positionally from 'recovered/resolved,unknown'


def test_repeated_outcome_tokens_not_double_counted_per_reaction(dataset):
    # CASE-D: 'Cardiac failure' with outcome cell 'unknown,unknown' -> one row, Unknown.
    d = dataset.rows[dataset.rows["safetyreportid"] == "CASE-D"]
    assert len(d) == 1
    assert d.iloc[0]["outcome"] == "Unknown"


def test_word_age_units_converted(dataset):
    b = dataset.rows[dataset.rows["safetyreportid"] == "CASE-B"].iloc[0]
    assert b["onsetage_years"] == pytest.approx(2.5)  # 30 months


def test_analyses_on_multi_format(dataset):
    cases, rows = dataset.cases, dataset.rows
    sv = run_analysis("serious_vs_nonserious", cases, rows)["data"]
    assert sv["serious_cases"] == {"count": 4, "pct": 80.0}

    ag = run_analysis("by_age_group", cases, rows)["data"]
    assert ag["<18"]["count"] == 2  # CASE-B (2.5y) + CASE-E (12y)
    assert ag["65-74"]["count"] == 1
    assert ag["Unknown"]["count"] == 0

    ob = run_analysis("outcomes_breakdown", cases, rows)["data"]
    counts = {o["outcome"]: o["count"] for o in ob["outcomes"]}
    assert counts == {
        "Recovered/resolved": 2,
        "Unknown": 3,
        "Not recovered/not resolved": 2,
        "Recovering/resolving": 1,
    }

    cc = run_analysis("country_field_consistency", cases, rows)["data"]
    assert cc["mismatch_count"] == 1  # CASE-D: gb vs uk

    ac = run_analysis("alert_cases_summary", cases, rows)["data"]
    assert ac["alert_cases"] == {"count": 4, "pct": 80.0}


def test_case_index_uses_aggregated_reactions(dataset):
    ci = run_analysis("case_index", dataset.cases, dataset.rows)["data"]
    by_id = {c["id"]: c for c in ci["cases"]}
    assert by_id["CASE-A"]["reactions"] == ["Acute kidney injury", "Bradycardia"]
    assert by_id["CASE-E"]["receivedate"] == "2025-10-05"
