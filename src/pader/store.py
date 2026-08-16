"""Analysis results store: persist every analysis as versioned JSON with provenance.

Each analysis record is written to outputs/analysis/<analysis_id>.json and a
manifest (outputs/analysis/_manifest.json) lists all records with dataset
fingerprint and timestamps. This is the audit trail that lets every report
number trace back to a specific analysis run.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def save_analysis(record: dict, dataset_meta: dict, analysis_dir: Path) -> Path:
    analysis_dir.mkdir(parents=True, exist_ok=True)
    payload = {
        "analysis_id": record["analysis_id"],
        "function": record["function"],
        "version": record["version"],
        "parameters": record["parameters"],
        "generated_at": _now(),
        "dataset": dataset_meta,
        "data": record["data"],
    }
    path = analysis_dir / f"{record['analysis_id']}.json"
    with open(path, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2, default=str)
    return path


def save_manifest(records: list[dict], dataset_meta: dict, analysis_dir: Path) -> Path:
    manifest = {
        "generated_at": _now(),
        "dataset": dataset_meta,
        "analyses": [
            {
                "analysis_id": r["analysis_id"],
                "function": r["function"],
                "version": r["version"],
                "parameters": r["parameters"],
            }
            for r in records
        ],
    }
    path = analysis_dir / "_manifest.json"
    with open(path, "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2)
    return path


def load_analysis(analysis_id: str, analysis_dir: Path) -> dict | None:
    path = analysis_dir / f"{analysis_id}.json"
    if not path.exists():
        return None
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def load_all_analyses(analysis_dir: Path) -> dict[str, dict]:
    """Return {analysis_id: record} for every saved analysis."""
    if not analysis_dir.exists():
        return {}
    out = {}
    for path in sorted(analysis_dir.glob("*.json")):
        if path.name == "_manifest.json":
            continue
        with open(path, encoding="utf-8") as f:
            rec = json.load(f)
        out[rec["analysis_id"]] = rec
    return out
