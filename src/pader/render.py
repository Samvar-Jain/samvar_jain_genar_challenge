"""Report renderer.

Assembles approved sections into the final Markdown document, in the section
order declared in the report type config (which mirrors the starter guide for
PADER). Only gate #2-approved LLM prose is included; template-mode sections
(Reporting Period, History of Actions, Case Index) render deterministically
from approved analyses. A deterministic Data Notes appendix documents pipeline
assumptions so the reader can audit grounding.
"""

from __future__ import annotations

from pathlib import Path

from .evidence import find_analysis
from .review import approved_section_texts
from .store import load_all_analyses


def _render_template_section(section_cfg: dict, analyses: dict[str, dict], dataset_meta: dict) -> str:
    """Deterministic rendering for template-mode sections."""
    sid = section_cfg["id"]
    # Normalize to data-only dicts keyed by analysis id.
    data_by_id = {aid: rec.get("data", rec) for aid, rec in analyses.items()}
    parts: list[str] = []

    if sid == "reporting_period":
        rp = find_analysis(data_by_id, "reporting_period") or {}
        if rp:
            parts.append(
                f"**Reporting period:** {rp['start']} to {rp['end']} "
                f"(spanning {rp['distinct_months']} distinct months, "
                f"{rp['span_days']} days)."
            )
            parts.append("")
            parts.append(
                "The period is computed as the range of report received dates "
                "(receivedate) in the dataset; it is not hardcoded."
            )
        else:
            parts.append("*Reporting period analysis not available.*")

    elif sid == "history_of_actions":
        parts.append(
            "No history-of-actions data (e.g., prior regulatory correspondence, "
            "safety review minutes, or action items) was provided for this exercise. "
            "This section therefore contains no entries, and no actions are inferred."
        )

    elif sid == "case_index":
        ci = find_analysis(data_by_id, "case_index") or {}
        cases = ci.get("cases", [])
        if not cases:
            parts.append("*Case index analysis not available.*")
        else:
            parts.append(f"Total cases listed: **{ci['total_cases']}**.")
            parts.append("")
            rows = []
            for c in cases:
                reactions = ", ".join(c["reactions"]) if c["reactions"] else "—"
                outcome = ", ".join(c["outcome"]) if c.get("outcome") else "—"
                rows.append(
                    f"| {c['id']} | {reactions} | {'Yes' if c['serious'] else 'No'} "
                    f"| {c['receivedate'] or '—'} | {c['country'] or '—'} | {outcome} |"
                )
            parts.append("| Case ID | Reaction(s) (PT) | Serious | Received | Country | Outcome |")
            parts.append("|---|---|---|---|---|---|")
            parts.extend(rows)

    else:
        parts.append(f"*Template rendering not implemented for section '{sid}'.*")

    return "\n".join(parts).rstrip() + "\n"


def _render_data_notes(dataset_meta: dict, analyses: dict[str, dict]) -> str:
    """Deterministic appendix: pipeline assumptions the reader must know."""
    notes = [
        "### Data Notes and Limitations",
        "",
        "- **Dedup convention:** a *case* is a unique `safetyreportid`. Case-level attributes "
        "come from the row with the highest `safetyreportversion` (follow-ups supersede "
        "earlier versions). Reaction-level counts count each distinct reported reaction per "
        "case; cells holding comma-separated reaction lists are exploded. This convention is "
        "applied consistently across all analyses.",
        "- **Seriousness sub-flags** (`seriousnessdeath`, etc.) are independent yes/no flags "
        "and are reported as such; they are not mutually exclusive and are never summed.",
        "- **System Organ Class (SOC):** no SOC field is present in the dataset; all reaction "
        "analyses are reported at MedDRA Preferred Term level.",
        "- **Country:** `occurcountry` is the primary country field; "
        "`primarysource_reportercountry` is secondary. Mismatches between the two are "
        "reported as a data-quality note, not corrected.",
        "- **Age:** bucketed from the numeric `patientonsetage` field converted to years using "
        "the onset-age unit field. Cases with a missing or not-specified unit are counted "
        "under Unknown (no unit is assumed). `patient_patientagegroup` was mostly blank.",
        "- **Outcomes:** paired positionally to reactions from the comma-separated outcome "
        "cell; reactions without a paired outcome are recorded as Unknown.",
        "- **Expectedness (labelled/unlabelled):** no product label/CCDS was supplied, so "
        "expectedness is out of scope for this version and is not assessed.",
        "- **History of actions:** none were provided; the report states this explicitly "
        "and invents nothing.",
        "- **Numbers:** every figure above was computed by Python from the approved analysis "
        "store; the narrative text was generated from those approved numbers only.",
    ]
    if dataset_meta:
        notes.insert(1, "")
        notes.insert(
            2,
            f"- **Dataset:** `{dataset_meta.get('source_file')}` — "
            f"{dataset_meta.get('row_count')} rows / {dataset_meta.get('case_count')} cases, "
            f"sha256 `{dataset_meta.get('sha256', '')[:12]}…`.",
        )
    return "\n".join(notes) + "\n"


def render_report(
    cfg: dict,
    rtype: str,
    analyses: dict[str, dict],
    approved_texts: dict[str, str],
    dataset_meta: dict,
    llm_used: bool,
) -> str:
    """Assemble the full Markdown report from approved sections only."""
    rc = cfg["report_types"][rtype]
    product = rc.get("product", "the product")
    title = rc.get("title", "Periodic Safety Report")

    out: list[str] = [
        f"# {title} — {product}",
        "",
        f"*Version 0 prototype. Generated: pipeline with deterministic analysis "
        f"{'and LLM narrative' if llm_used else 'with template-drafted narrative (no LLM call)'}.*",
        "",
    ]

    pending: list[str] = []
    for sec in rc["sections"]:
        out.append(f"## {sec['title']}")
        out.append("")
        sid = sec["id"]
        if sec["mode"] == "template":
            body = _render_template_section(sec, analyses, dataset_meta)
        else:
            text = approved_texts.get(sid)
            if text:
                body = text
            else:
                pending.append(sid)
                body = (
                    f"*This section is pending human review (gate #2) and is not included "
                    f"in this render. Run `python -m pader.cli review-sections` to approve or "
                    f"edit the draft in `outputs/review/sections/{sid}.json`.*"
                )
        out.append(body)
        out.append("")

    out.append(_render_data_notes(dataset_meta, analyses))

    if pending:
        out.append("")
        out.append(f"*Sections pending review: {', '.join(pending)}.*")
        out.append("")

    return "\n".join(out)


def write_report(markdown: str, out_path: str | Path) -> Path:
    path = Path(out_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(markdown, encoding="utf-8")
    return path
