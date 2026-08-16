from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest

from pader.data_layer import DataValidationError, load_csv

FIXTURES = Path(__file__).parent / "fixtures"


def test_loads_rows_and_cases(dataset):
    assert len(dataset.rows) == 8
    assert len(dataset.cases) == 5
    assert dataset.rows["receivedate"].iloc[0].isoformat() == "2025-01-15"


def test_dedupe_convention_multi_reaction_case(dataset):
    """Case-level: one row per unique safetyreportid; reactions aggregated."""
    assert len(dataset.cases) == 5
    case1 = dataset.cases[dataset.cases["safetyreportid"] == "CASE-1"].iloc[0]
    assert case1["reactions"] == ["Acute kidney injury", "Bradycardia"]


def test_reaction_rows_preserved(dataset):
    """Row-level: the two reaction rows for CASE-1 both exist."""
    sub = dataset.rows[dataset.rows["safetyreportid"] == "CASE-1"]
    assert len(sub) == 2
    assert set(sub["pt"]) == {"Acute kidney injury", "Bradycardia"}


def test_serious_parsed_as_bool(dataset):
    assert dataset.cases["serious"].tolist() == [True, True, False, True, True]


def test_onset_age_unit_conversion(dataset):
    """CASE-3 onset age 30 months -> 2.5 years."""
    row = dataset.rows[dataset.rows["safetyreportid"] == "CASE-3"].iloc[0]
    assert row["onsetage_years"] == pytest.approx(2.5)


def test_outcome_codes_mapped(dataset):
    outcomes = sorted(set(dataset.rows["outcome"]))
    assert "Recovered/resolved" in outcomes
    assert "Not recovered/not resolved" in outcomes
    assert "Fatal" not in outcomes


def test_country_uppercased_and_kept(dataset):
    assert set(dataset.cases["occurcountry"]) == {"US", "DE", "FR", "GB"}
    case4 = dataset.cases[dataset.cases["safetyreportid"] == "CASE-4"].iloc[0]
    assert case4["occurcountry"] == "GB"
    assert case4["reportercountry"] == "UK"


def test_missing_critical_column_fails_loudly(tmp_path):
    bad = tmp_path / "bad.csv"
    bad.write_text("safetyreportid,serious\n1,1\n", encoding="utf-8")
    with pytest.raises(DataValidationError, match="receivedate"):
        load_csv(bad)


def test_malformed_serious_fails_loudly(tmp_path):
    bad = tmp_path / "bad.csv"
    bad.write_text(
        "safetyreportid,serious,receivedate\n"
        "1,maybe,2025-01-01\n",
        encoding="utf-8",
    )
    with pytest.raises(DataValidationError, match="serious"):
        load_csv(bad)


def test_unparseable_receivedate_fails_loudly(tmp_path):
    bad = tmp_path / "bad.csv"
    bad.write_text(
        "safetyreportid,serious,receivedate\n"
        "1,1,not-a-date\n",
        encoding="utf-8",
    )
    with pytest.raises(DataValidationError, match="receivedate"):
        load_csv(bad)


def test_missing_file_fails_loudly():
    with pytest.raises(DataValidationError, match="not found"):
        load_csv(FIXTURES / "does_not_exist.csv")


def test_us_format_receivedate(tmp_path):
    csv = tmp_path / "us_dates.csv"
    csv.write_text(
        "safetyreportid,serious,receivedate\n"
        "1,1,01/15/2025\n"
        "2,0,12/31/2024\n",
        encoding="utf-8",
    )
    ds = load_csv(csv)
    assert ds.cases["receivedate"].iloc[0].isoformat() == "2025-01-15"
    assert ds.cases["receivedate"].iloc[1].isoformat() == "2024-12-31"
