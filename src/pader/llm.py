"""LLM section generator.

One call per section. The system prompt (prompts/system.md) is minimal and
stable; the per-call user content is the evidence packet (instructions +
approved numbers). The LLM writes prose and computes nothing.

Providers (declared in report_config.yaml under `llm.provider`):
  - "gemini"    (default)  -> google-genai SDK, key from GEMINI_API_KEY or GOOGLE_API_KEY
  - "anthropic"            -> anthropic SDK, key from ANTHROPIC_API_KEY

Fallback: when no API key is set (or --no-llm), sections are drafted
deterministically from the packet data by template_prose(). Those drafts are
labeled as template drafts and still pass through gate #2 and the same
grounding checks.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from .evidence import find_analysis, format_packet_for_llm

SYSTEM_PROMPT_PATH = Path("prompts/system.md")


def load_system_prompt(path: str | Path = SYSTEM_PROMPT_PATH) -> str:
    p = Path(path)
    if p.exists():
        return p.read_text(encoding="utf-8").strip()
    return (
        "You are drafting one section of a regulatory safety report from "
        "pre-approved data. Never state a number not given to you. Never draw a "
        "causal or safety conclusion the data does not support. Use a neutral, "
        "regulatory tone."
    )


def generate_section_llm(
    packet: dict,
    model: str,
    max_tokens: int = 900,
    system_prompt: str | None = None,
    provider: str = "gemini",
) -> tuple[str, dict]:
    """One API call for one section. Returns (text, meta)."""
    if provider == "gemini":
        return _generate_gemini(packet, model, max_tokens, system_prompt)
    if provider == "anthropic":
        return _generate_anthropic(packet, model, max_tokens, system_prompt)
    raise RuntimeError(
        f"unknown LLM provider {provider!r}; supported: 'gemini', 'anthropic' "
        "(set llm.provider in report_config.yaml)"
    )


def _generate_gemini(
    packet: dict,
    model: str,
    max_tokens: int = 900,
    system_prompt: str | None = None,
) -> tuple[str, dict]:
    """One Gemini API call via the google-genai SDK."""
    try:
        from google import genai  # lazy: only needed when actually calling the LLM
    except ImportError as e:
        raise RuntimeError(
            "google-genai package not installed; run 'pip install -r requirements.txt' "
            "or use --no-llm for deterministic template drafts"
        ) from e

    key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
    if not key:
        raise RuntimeError(
            "GEMINI_API_KEY (or GOOGLE_API_KEY) not set; set it or use --no-llm for "
            "deterministic template drafts"
        )

    system = system_prompt or load_system_prompt()
    user_content = format_packet_for_llm(packet)

    client = genai.Client(api_key=key)
    resp = client.models.generate_content(
        model=model,
        contents=user_content,
        config=genai.types.GenerateContentConfig(
            system_instruction=system,
            max_output_tokens=max_tokens,
            temperature=0,
        ),
    )
    text = (resp.text or "").strip()
    meta = {
        "provider": "gemini",
        "model": model,
        "input_tokens": getattr(getattr(resp, "usage_metadata", None), "prompt_token_count", None),
        "output_tokens": getattr(getattr(resp, "usage_metadata", None), "candidates_token_count", None),
        "system_prompt": system,
        "user_content": user_content,
    }
    return text, meta


def _generate_anthropic(
    packet: dict,
    model: str,
    max_tokens: int = 900,
    system_prompt: str | None = None,
) -> tuple[str, dict]:
    """One Anthropic API call for one section. Returns (text, meta)."""
    try:
        import anthropic  # lazy: only needed when actually calling the LLM
    except ImportError as e:
        raise RuntimeError(
            "anthropic package not installed; run 'pip install -r requirements.txt' "
            "or use --no-llm for deterministic template drafts"
        ) from e

    key = os.environ.get("ANTHROPIC_API_KEY")
    if not key:
        raise RuntimeError(
            "ANTHROPIC_API_KEY not set; set it or use --no-llm for deterministic "
            "template drafts"
        )

    system = system_prompt or load_system_prompt()
    user_content = format_packet_for_llm(packet)

    client = anthropic.Anthropic(api_key=key)
    resp = client.messages.create(
        model=model,
        max_tokens=max_tokens,
        temperature=0,
        system=system,
        messages=[{"role": "user", "content": user_content}],
    )
    text = "".join(block.text for block in resp.content if block.type == "text").strip()
    meta = {
        "provider": "anthropic",
        "model": model,
        "input_tokens": resp.usage.input_tokens if resp.usage else None,
        "output_tokens": resp.usage.output_tokens if resp.usage else None,
        "system_prompt": system,
        "user_content": user_content,
    }
    return text, meta


# ---------------------------------------------------------------------------
# Deterministic template fallback (no LLM). Grounded by construction: every
# number is copied from the packet, and the post-generation checks still run.
# ---------------------------------------------------------------------------

def _fmt_pct(pct: float | int) -> str:
    return f"{pct:.1f}%"


def _top_reaction_sentence(reactions: list[dict]) -> str:
    if not reactions:
        return ""
    first = reactions[0]
    return (
        f"The most frequently reported reaction was {first['term']} "
        f"({first['count']} reports, {_fmt_pct(first['pct'])} of reaction-level entries)."
    )


def template_prose(section_id: str, packet: dict) -> str:
    """Deterministic, number-exact prose for a section. Neutral, no conclusions."""
    ev = packet.get("evidence", {})
    lines: list[str] = []

    rp = find_analysis(ev, "reporting_period")
    if rp:
        lines.append(
            f"This report covers the period {rp['start']} to {rp['end']} "
            f"({rp['distinct_months']} distinct months), computed from the receivedate "
            "range in the dataset."
        )

    tc = find_analysis(ev, "total_cases")
    if tc:
        lines.append(
            f"The dataset contains {tc['total_cases']} unique cases "
            f"({tc['total_rows']} reaction-level rows; some cases report more than one reaction)."
        )

    s = find_analysis(ev, "serious_vs_nonserious")
    if s:
        lines.append(
            f"Of the {s['total_cases']} cases, {s['serious_cases']['count']} "
            f"({_fmt_pct(s['serious_cases']['pct'])}) were serious and "
            f"{s['non_serious_cases']['count']} ({_fmt_pct(s['non_serious_cases']['pct'])}) "
            "were non-serious."
        )

    sb = find_analysis(ev, "seriousness_breakdown")
    if sb:
        parts = []
        for flag, info in sb["flags"].items():
            parts.append(f"{flag.replace('seriousness', '')}: {info['count']} ({_fmt_pct(info['pct'])})")
        lines.append(
            "Seriousness sub-flags (independent, non-mutually-exclusive) across all cases: "
            + "; ".join(parts) + "."
        )

    ag = find_analysis(ev, "by_age_group")
    if ag:
        parts = []
        for bucket in ("<18", "18-44", "45-64", "65-74", "75+", "Unknown"):
            info = ag[bucket]
            parts.append(f"{bucket}: {info['count']} ({_fmt_pct(info['pct'])})")
        lines.append("Cases by age group (bucketed from onset age): " + "; ".join(parts) + ".")

    sx = find_analysis(ev, "by_sex")
    if sx:
        parts = [f"{k}: {v['count']} ({_fmt_pct(v['pct'])})" for k, v in sx.items()]
        lines.append("Cases by sex: " + "; ".join(parts) + ".")

    bc = find_analysis(ev, "by_country")
    if bc:
        parts = [f"{c['country']}: {c['count']} ({_fmt_pct(c['pct'])})" for c in bc["countries"][:5]]
        lines.append(
            f"Cases by country of occurrence (field: {bc['field_used']}), top five: "
            + "; ".join(parts) + "."
        )

    tr = find_analysis(ev, "top_reactions")
    if tr:
        parts = [f"{r['term']}: {r['count']} ({_fmt_pct(r['pct'])})" for r in tr["reactions"]]
        lines.append("Most frequently reported reactions (PT level): " + "; ".join(parts) + ".")

    sr = find_analysis(ev, "top_serious_reactions")
    if sr:
        parts = [f"{r['term']}: {r['count']} ({_fmt_pct(r['pct'])})" for r in sr["reactions"]]
        lines.append(
            f"Most frequently reported reactions among the {sr['serious_cases']} serious cases: "
            + "; ".join(parts) + "."
        )

    ob = find_analysis(ev, "outcomes_breakdown")
    if ob:
        parts = [f"{o['outcome']}: {o['count']} ({_fmt_pct(o['pct'])})" for o in ob["outcomes"]]
        lines.append("Reaction outcomes (reaction-level): " + "; ".join(parts) + ".")

    ac = find_analysis(ev, "alert_cases_summary")
    if ac:
        if ac.get("available"):
            lines.append(
                f"Cases meeting fulfillexpeditecriteria (15-day alert): {ac['alert_cases']['count']} "
                f"({_fmt_pct(ac['alert_cases']['pct'])} of cases)."
            )
        else:
            lines.append("15-day alert analysis is not available for this dataset.")

    tt = find_analysis(ev, "trend_over_time")
    if tt:
        vols = tt["monthly_cases"]
        if vols:
            months = ", ".join(f"{m['month']} ({m['cases']})" for m in vols)
            lines.append(f"Monthly case volume by receivedate: {months}.")
        for rs in tt["top_reaction_monthly"]:
            months = ", ".join(f"{m['month']} ({m['count']})" for m in rs["months"])
            lines.append(f"Monthly reports of {rs['reaction']}: {months}.")

    if not lines:
        lines.append("No approved analysis data is available for this section.")

    return "\n".join(lines)
