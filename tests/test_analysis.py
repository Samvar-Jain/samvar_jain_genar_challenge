from __future__ import annotations

from pader.analysis import run_analysis


def test_reporting_period(cases, rows):
    rec = run_analysis("reporting_period", cases, rows)
    d = rec["data"]
    assert d["start"] == "2025-01-15"
    assert d["end"] == "2025-09-30"
    assert d["distinct_months"] == 5
    assert d["span_days"] == 258


def test_total_cases_and_rows(cases, rows):
    d = run_analysis("total_cases", cases, rows)["data"]
    assert d["total_cases"] == 5
    assert d["total_rows"] == 8


def test_serious_vs_nonserious(cases, rows):
    d = run_analysis("serious_vs_nonserious", cases, rows)["data"]
    assert d["total_cases"] == 5
    assert d["serious_cases"] == {"count": 4, "pct": 80.0}
    assert d["non_serious_cases"] == {"count": 1, "pct": 20.0}


def test_seriousness_breakdown_non_mutually_exclusive(cases, rows):
    d = run_analysis("seriousness_breakdown", cases, rows)["data"]
    flags = d["flags"]
    assert flags["seriousnessdeath"]["count"] == 2
    assert flags["seriousnesslifethreatening"]["count"] == 1
    assert flags["seriousnesshospitalization"]["count"] == 1
    assert flags["seriousnessdisabling"]["count"] == 1
    assert flags["seriousnesscongenitalanomali"]["count"] == 0
    assert flags["seriousnessother"]["count"] == 1
    # Sum of flags must NOT equal serious count (they are independent) - sanity check.
    total = sum(f["count"] for f in flags.values())
    assert total != 4  # would be 6 if summed naively


def test_by_age_group(cases, rows):
    d = run_analysis("by_age_group", cases, rows)["data"]
    assert d["<18"]["count"] == 2
    assert d["18-44"]["count"] == 0
    assert d["45-64"]["count"] == 1
    assert d["65-74"]["count"] == 1
    assert d["75+"]["count"] == 1
    assert d["Unknown"]["count"] == 0


def test_by_sex(cases, rows):
    d = run_analysis("by_sex", cases, rows)["data"]
    assert d["Male"]["count"] == 2
    assert d["Female"]["count"] == 2
    assert d["Unknown"]["count"] == 1


def test_by_country(cases, rows):
    d = run_analysis("by_country", cases, rows)["data"]
    assert d["field_used"] == "occurcountry"
    counts = {c["country"]: c["count"] for c in d["countries"]}
    assert counts == {"US": 2, "DE": 1, "FR": 1, "GB": 1}


def test_country_field_consistency(cases, rows):
    d = run_analysis("country_field_consistency", cases, rows)["data"]
    assert d["mismatch_count"] == 1  # CASE-4: GB vs UK


def test_top_reactions(cases, rows):
    d = run_analysis("top_reactions", cases, rows)["data"]
    assert d["total_reaction_rows"] == 8
    first = d["reactions"][0]
    assert first["term"] == "Acute kidney injury"
    assert first["count"] == 2
    assert first["pct"] == 25.0
    assert len(d["reactions"]) == 7  # 7 distinct PTs in the fixture


def test_top_serious_reactions(cases, rows):
    d = run_analysis("top_serious_reactions", cases, rows)["data"]
    assert d["serious_cases"] == 4
    assert d["serious_reaction_rows"] == 7
    terms = [r["term"] for r in d["reactions"]]
    assert terms[0] == "Acute kidney injury"
    assert "Headache" not in terms  # Headache belongs to the non-serious case


def test_outcomes_breakdown(cases, rows):
    d = run_analysis("outcomes_breakdown", cases, rows)["data"]
    counts = {o["outcome"]: o["count"] for o in d["outcomes"]}
    assert counts["Recovered/resolved"] == 3
    assert counts["Not recovered/not resolved"] == 3
    assert counts["Recovering/resolving"] == 1
    assert counts["Unknown"] == 1


def test_alert_cases_summary(cases, rows):
    d = run_analysis("alert_cases_summary", cases, rows)["data"]
    assert d["available"] is True
    assert d["alert_cases"] == {"count": 4, "pct": 80.0}


def test_trend_over_time(cases, rows):
    d = run_analysis("trend_over_time", cases, rows)["data"]
    months = {m["month"]: m["cases"] for m in d["monthly_cases"]}
    assert months == {"2025-01": 1, "2025-03": 1, "2025-05": 1, "2025-07": 1, "2025-09": 1}
    top = d["top_reaction_monthly"]
    assert top[0]["reaction"] == "Acute kidney injury"
    aki = {m["month"]: m["count"] for m in top[0]["months"]}
    assert aki == {"2025-01": 1, "2025-03": 1}


def test_case_index(cases, rows):
    d = run_analysis("case_index", cases, rows)["data"]
    assert d["total_cases"] == 5
    assert d["cases"][0]["id"] == "CASE-1"  # sorted by receivedate
    assert d["cases"][0]["reactions"] == ["Acute kidney injury", "Bradycardia"]
    assert d["cases"][-1]["id"] == "CASE-5"


def test_analysis_ids_are_stable_and_unique(cases, rows):
    from pader.analysis import run_all_analyses

    records = run_all_analyses(cases, rows)
    ids = [r["analysis_id"] for r in records]
    assert len(ids) == len(set(ids))
    for r in records:
        assert r["function"] in ("reporting_period", "total_cases", "serious_vs_nonserious",
                                 "seriousness_breakdown", "by_age_group", "by_sex", "by_country",
                                 "country_field_consistency", "top_reactions", "top_serious_reactions",
                                 "outcomes_breakdown", "alert_cases_summary", "trend_over_time",
                                 "case_index")
