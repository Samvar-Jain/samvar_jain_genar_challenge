from __future__ import annotations

from pathlib import Path

import pytest

from pader.analysis import run_all_analyses
from pader.data_layer import load_csv
from pader.evidence import EvidenceError, build_packet

FIXTURES = Path(__file__).parent / "fixtures"

SECTION = {
    "id": "narrative_summary",
    "title": "Narrative Summary and Analysis",
    "mode": "llm",
    "prompt": "prompts/sections/narrative_summary.md",
    "analyses": ["total_cases.v1", "serious_vs_nonserious.v1"],
}


@pytest.fixture(scope="module")
def pipeline(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("pipeline")
    dataset = load_csv(FIXTURES / "sample_icsr.csv")
    records = run_all_analyses(dataset.cases, dataset.rows)
    analyses = {r["analysis_id"]: r for r in records}
    return tmp, analyses


def _packet(tmp, analyses, approved):
    return build_packet(SECTION, analyses, approved, tmp)


def test_packet_contains_only_approved(pipeline):
    tmp, analyses = pipeline
    approved = {"total_cases.v1", "serious_vs_nonserious.v1"}
    packet = _packet(tmp, analyses, approved)
    assert set(packet["evidence"]) == {"total_cases.v1", "serious_vs_nonserious.v1"}
    assert packet["section"] == "narrative_summary"
    assert "instructions" in packet and len(packet["instructions"]) > 50


def test_flagged_analysis_excluded_from_llm_section(pipeline):
    tmp, analyses = pipeline
    # Only one of the two needed analyses approved -> LLM section cannot build.
    approved = {"total_cases.v1"}
    with pytest.raises(EvidenceError):
        _packet(tmp, analyses, approved)


def test_missing_analysis_excluded_from_llm_section(pipeline):
    tmp, analyses = pipeline
    approved = {"total_cases.v1", "serious_vs_nonserious.v1"}
    section = dict(SECTION, analyses=["total_cases.v1", "does_not_exist.v1"])
    with pytest.raises(EvidenceError):
        build_packet(section, analyses, approved, tmp)
