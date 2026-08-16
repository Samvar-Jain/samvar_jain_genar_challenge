"""Human review gates (gate #1 for analyses, gate #2 for generated text).

Mechanism: one JSON file per item under outputs/review/. A human (or the CLI)
sets status to approved / flagged / pending. Flagged or pending items never
flow downstream:

    gate #1  outputs/review/analyses/<analysis_id>.json
    gate #2  outputs/review/sections/<section_id>.json   (draft text + checks)

A working CLI (pader review --approve ...) plus JSON editing are both supported.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from .store import load_all_analyses

STATUS_PENDING = "pending"
STATUS_APPROVED = "approved"
STATUS_FLAGGED = "flagged"


def _read_json(path: Path) -> dict:
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2)


# ---------------------------------------------------------------------------
# Gate #1: analyses
# ---------------------------------------------------------------------------

def init_analysis_gates(analysis_dir: Path, review_dir: Path) -> list[Path]:
    """Create a pending gate file for every analysis record."""
    review_dir = review_dir / "analyses"
    review_dir.mkdir(parents=True, exist_ok=True)
    written = []
    for analysis_id in load_all_analyses(analysis_dir):
        path = review_dir / f"{analysis_id}.json"
        if not path.exists():
            _write_json(path, {"status": STATUS_PENDING, "reviewer_notes": "", "reviewed_at": None})
        written.append(path)
    return written


def set_analysis_status(analysis_id: str, status: str, review_dir: Path, note: str = "") -> Path:
    path = review_dir / "analyses" / f"{analysis_id}.json"
    if not path.exists():
        raise FileNotFoundError(f"no review gate for analysis {analysis_id}; run the analyze step first")
    payload = _read_json(path)
    payload["status"] = status
    if note:
        payload["reviewer_notes"] = note
    payload["reviewed_at"] = __import__("datetime").datetime.now().isoformat(timespec="seconds")
    _write_json(path, payload)
    return path


def analysis_status(analysis_id: str, review_dir: Path) -> str:
    path = review_dir / "analyses" / f"{analysis_id}.json"
    if not path.exists():
        return STATUS_PENDING
    return _read_json(path).get("status", STATUS_PENDING)


def approved_analysis_ids(review_dir: Path) -> set[str]:
    dir_ = review_dir / "analyses"
    if not dir_.exists():
        return set()
    out = set()
    for path in dir_.glob("*.json"):
        if _read_json(path).get("status") == STATUS_APPROVED:
            out.add(path.stem)
    return out


# ---------------------------------------------------------------------------
# Gate #2: generated section text
# ---------------------------------------------------------------------------

def save_section_draft(section_id: str, draft: str, checks: dict, review_dir: Path) -> Path:
    path = review_dir / "sections" / f"{section_id}.json"
    payload = {
        "status": STATUS_FLAGGED if checks.get("needs_review") else STATUS_PENDING,
        "draft": draft,
        "edited_text": None,
        "checks": checks,
        "reviewed_at": None,
    }
    _write_json(path, payload)
    return path


def set_section_status(section_id: str, status: str, review_dir: Path, edited_text: str | None = None) -> Path:
    path = review_dir / "sections" / f"{section_id}.json"
    if not path.exists():
        raise FileNotFoundError(f"no review gate for section {section_id}; run the generate step first")
    payload = _read_json(path)
    payload["status"] = status
    if edited_text is not None:
        payload["edited_text"] = edited_text
    payload["reviewed_at"] = __import__("datetime").datetime.now().isoformat(timespec="seconds")
    _write_json(path, payload)
    return path


def approved_section_texts(review_dir: Path) -> dict[str, str]:
    """Return {section_id: text} for approved gate #2 sections (edited text wins)."""
    dir_ = review_dir / "sections"
    out = {}
    if not dir_.exists():
        return out
    for path in dir_.glob("*.json"):
        payload = _read_json(path)
        if payload.get("status") == STATUS_APPROVED:
            text = payload.get("edited_text") or payload.get("draft") or ""
            out[path.stem] = text
    return out


# ---------------------------------------------------------------------------
# Post-generation checks (run at generate time, drive gate #2 status)
# ---------------------------------------------------------------------------

# Conclusion-language: sentences containing these get extra human scrutiny.
BANNED_PHRASES = [
    "no safety concern",
    "no safety signal",
    "confirms",
    "confirmed",
    "causal",
    "causality",
    "signal",
    "proves",
    "proven",
    "demonstrates",
    "establishes",
    "likely due to",
    "may be caused by",
]

_NUMBER_RE = re.compile(r"(?<!\d)(\d{1,3}(?:,\d{3})*|\d+)(?:\.\d+)?(?!\d)")


def check_banned_phrases(text: str) -> list[str]:
    hits = []
    for sentence in re.split(r"(?<=[.!?])\s+", text):
        low = sentence.lower()
        for phrase in BANNED_PHRASES:
            if phrase in low:
                hits.append({"sentence": sentence.strip(), "phrase": phrase})
                break
    return hits


def check_number_traceability(text: str, packet: dict) -> list[str]:
    """Every number in the generated text must appear in the evidence packet.

    Loose-but-useful heuristic: extract standalone numbers from the text and
    verify each appears as a value in the serialized packet. Violations are
    flagged for human review, not silently dropped.
    """
    packet_text = str(packet)
    violations = []
    for num in _NUMBER_RE.findall(text):
        normalized = num.replace(",", "")
        # Skip short numbers that are almost certainly prose (1, 2, ...) - too noisy.
        if normalized in {"1", "2", "3"} and num not in packet_text:
            continue
        if normalized not in packet_text:
            violations.append(num)
    return violations


def run_postgen_checks(text: str, packet: dict) -> dict:
    banned = check_banned_phrases(text)
    untraced = check_number_traceability(text, packet)
    return {
        "needs_review": bool(banned or untraced),
        "banned_phrases": banned,
        "untraced_numbers": untraced,
    }
