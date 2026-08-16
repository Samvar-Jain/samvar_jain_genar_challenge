"""Evidence packet assembler.

For a given section, look up the analysis ids it needs in the report type
config, pull ONLY the approved results for those ids, and package them as a
small structured object plus a short section-specific instruction block.

Never passes the raw CSV or the full analysis store to the LLM. The packet is
the artifact shown in the README as "the actual prompt/context template".
"""

from __future__ import annotations

import json
from pathlib import Path

from .review import approved_analysis_ids


class EvidenceError(Exception):
    pass


def find_analysis(mapping: dict, name: str):
    """Resolve an analysis by function name, regardless of version suffix.

    Works on any dict keyed by analysis id (e.g. 'total_cases.v1'):
    exact match first, then prefix match on 'name.'.
    """
    if name in mapping:
        return mapping[name]
    prefix = name + "."
    for k, v in mapping.items():
        if k.startswith(prefix):
            return v
    return None


def _section_instructions(section_cfg: dict, prompts_dir: Path) -> str:
    """Load the static instruction block for this section from its prompt template.

    The template file may contain the full user prompt (instructions + a
    {{evidence}} placeholder); we extract the instruction portion and attach it
    to the packet so the packet is self-contained.
    """
    prompt_rel = section_cfg.get("prompt")
    if not prompt_rel:
        return "Summarize only the figures above. Do not infer safety conclusions not present in the data. Do not state or imply causality. Use a neutral, regulatory tone. Do not invent numbers not given here."
    path = prompts_dir / prompt_rel
    if not path.exists():
        return "Summarize only the figures above. Do not infer safety conclusions not present in the data. Do not state or imply causality. Use a neutral, regulatory tone. Do not invent numbers not given here."
    text = path.read_text(encoding="utf-8")
    # Template = instruction block + optional {{evidence}} placeholder.
    if "{{evidence}}" in text:
        text = text.split("{{evidence}}")[0]
    return text.strip()


def build_packet(
    section_cfg: dict,
    all_analyses: dict[str, dict],
    approved: set[str],
    prompts_dir: Path,
) -> dict:
    """Build the evidence packet for one section from approved analyses only."""
    needed = section_cfg.get("analyses", [])
    evidence: dict[str, dict] = {}
    missing: list[str] = []
    excluded: list[str] = []

    for aid in needed:
        rec = all_analyses.get(aid)
        if rec is None:
            missing.append(aid)
            continue
        if aid not in approved:
            excluded.append(aid)
            continue
        evidence[aid] = rec["data"]

    packet = {
        "section": section_cfg["id"],
        "section_title": section_cfg["title"],
        "evidence": evidence,
        "instructions": _section_instructions(section_cfg, prompts_dir),
    }
    if missing:
        packet["missing_analyses"] = missing
    if excluded:
        packet["excluded_flagged_analyses"] = excluded

    if section_cfg["mode"] == "llm" and (missing or excluded):
        raise EvidenceError(
            f"section '{section_cfg['id']}' cannot be generated: "
            f"analyses missing={missing or 'none'}, not approved={excluded or 'none'}. "
            "Approve them (or re-run analyze) before generating."
        )
    return packet


def save_packet(packet: dict, section_id: str, packets_dir: Path) -> Path:
    packets_dir.mkdir(parents=True, exist_ok=True)
    path = packets_dir / f"{section_id}.json"
    with open(path, "w", encoding="utf-8") as f:
        json.dump(packet, f, indent=2)
    return path


def format_packet_for_llm(packet: dict) -> str:
    """Serialize the packet exactly as it is sent to the LLM (user content)."""
    return json.dumps(packet, indent=2, default=str)
