"""CLI orchestrator for the PADER pipeline.

    python -m pader.cli analyze --input data/<csv>            # data -> analysis store
    python -m pader.cli review --list                         # gate #1 (approve/flag analyses)
    python -m pader.cli generate [--no-llm]                   # evidence packets -> drafts -> gate #2
    python -m pader.cli review-sections --list                # gate #2 (approve/edit/flag text)
    python -m pader.cli render                                # approved sections -> report_output.md
    python -m pader.cli run --input data/<csv> --auto-approve # everything, one command

Default input: data/Bisoprolol_icsr_sample_1068rows.csv (drop the real CSV there).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from . import config as cfgmod
from . import render as rendermod
from . import review as reviewmod
from .analysis import run_all_analyses
from .config import get_report_type, load_config
from .data_layer import DataValidationError, load_csv
from .evidence import build_packet, save_packet
from .llm import generate_section_llm, load_system_prompt, template_prose
from .review import (
    STATUS_APPROVED,
    STATUS_FLAGGED,
    approved_analysis_ids,
    approved_section_texts,
    init_analysis_gates,
    run_postgen_checks,
    save_section_draft,
    set_analysis_status,
    set_section_status,
)
from .store import load_all_analyses, save_analysis, save_manifest

DEFAULT_INPUT = "data/Bisoprolol_icsr_sample_1068rows.xlsx"
DEFAULT_OUT = "outputs"
DEFAULT_RTYPE = "pader"


def _paths(out: Path) -> dict[str, Path]:
    return {
        "analysis": out / "analysis",
        "packets": out / "packets",
        "review": out / "review",
        "prompts_log": out / "prompts_log",
    }


def _load_llm_settings(cfg: dict) -> tuple[str, str, int]:
    """Return (provider, model, max_tokens) from config with env overrides."""
    llm = cfg.get("llm", {})
    provider = llm.get("provider", "gemini")
    env_model = "ANTHROPIC_MODEL" if provider == "anthropic" else "GEMINI_MODEL"
    default_model = "claude-sonnet-4-20250514" if provider == "anthropic" else "gemini-2.5-flash"
    model = os.environ.get(env_model) or llm.get("model", default_model)
    max_tokens = int(llm.get("max_tokens", 900))
    return provider, model, max_tokens


# ---------------------------------------------------------------------------
# Steps
# ---------------------------------------------------------------------------

def cmd_analyze(args) -> int:
    cfg = load_config(args.config)
    try:
        dataset = load_csv(args.input)
    except DataValidationError as e:
        print(f"[analyze] ERROR: {e}")
        return 1

    paths = _paths(Path(args.out))
    records = run_all_analyses(dataset.cases, dataset.rows)
    dataset_meta = dataset.metadata()

    # Invalidate prior review approvals if the dataset changed (grounding safety).
    manifest_path = paths["analysis"] / "_manifest.json"
    if manifest_path.exists():
        with open(manifest_path, encoding="utf-8") as f:
            old = json.load(f)
        if old.get("dataset", {}).get("sha256") != dataset_meta["sha256"]:
            for gate in (paths["review"] / "analyses").glob("*.json"):
                gate.unlink()
            print("[analyze] dataset changed since last run; prior analysis approvals invalidated.")

    for rec in records:
        p = save_analysis(rec, dataset_meta, paths["analysis"])
        print(f"[analyze] saved {rec['analysis_id']} -> {p}")
    save_manifest(records, dataset_meta, paths["analysis"])
    n_gates = len(init_analysis_gates(paths["analysis"], paths["review"]))
    print(f"[analyze] dataset: {dataset_meta['row_count']} rows / {dataset_meta['case_count']} cases "
          f"(sha256 {dataset_meta['sha256'][:12]}…)")
    for issue in dataset.issues:
        print(f"[analyze] note: unmapped column '{issue.column}'")
    print(f"[analyze] review gate #1 initialized ({n_gates} analyses, status=pending). "
          "Approve them with: python -m pader.cli review --approve all")
    return 0


def cmd_review(args) -> int:
    paths = _paths(Path(args.out))
    review_dir = paths["review"]
    if args.list:
        for analysis_id in sorted(load_all_analyses(paths["analysis"])):
            st = reviewmod.analysis_status(analysis_id, review_dir)
            print(f"  [{st:8s}] {analysis_id}")
        return 0
    if args.approve:
        ids = [a for a in sorted(load_all_analyses(paths["analysis"])) if args.approve == "all" or a == args.approve]
        for aid in ids:
            set_analysis_status(aid, STATUS_APPROVED, review_dir, note="approved via CLI")
            print(f"[review] approved {aid}")
        return 0
    if args.flag:
        set_analysis_status(args.flag, STATUS_FLAGGED, review_dir, note=args.note or "flagged via CLI")
        print(f"[review] flagged {args.flag}")
        return 0
    print("usage: python -m pader.cli review --list | --approve <id|all> | --flag <id> [--note ...]")
    return 1


def cmd_generate(args) -> int:
    cfg = load_config(args.config)
    rc = get_report_type(cfg, args.rtype)
    paths = _paths(Path(args.out))

    analyses = load_all_analyses(paths["analysis"])
    if not analyses:
        print("[generate] ERROR: no analyses found; run the analyze step first.")
        return 1
    approved = approved_analysis_ids(paths["review"])
    if not approved:
        print("[generate] ERROR: no approved analyses (gate #1). "
              "Run: python -m pader.cli review --approve all")
        return 1

    llm_used = not args.no_llm
    provider, model, max_tokens = (None, None, None)
    system_prompt = None
    if llm_used:
        provider, model, max_tokens = _load_llm_settings(cfg)
        system_prompt = load_system_prompt()

    generated = 0
    for sec in rc["sections"]:
        if sec["mode"] != "llm":
            continue
        try:
            packet = build_packet(sec, analyses, approved, Path("."))
        except Exception as e:
            print(f"[generate] skipping '{sec['id']}': {e}")
            continue
        save_packet(packet, sec["id"], paths["packets"])

        if llm_used:
            try:
                text, meta = generate_section_llm(packet, model, max_tokens, system_prompt, provider=provider)
            except RuntimeError as e:
                print(f"[generate] LLM unavailable for '{sec['id']}' ({e}); "
                      "falling back to deterministic template drafts for the rest of the run.")
                llm_used = False
                text = template_prose(sec["id"], packet)
        else:
            text = template_prose(sec["id"], packet)

        checks = run_postgen_checks(text, packet)
        save_section_draft(sec["id"], text, checks, paths["review"])
        generated += 1
        status = "FLAGGED (needs review)" if checks["needs_review"] else "pending"
        print(f"[generate] drafted '{sec['id']}' [{status}]")
        if checks["banned_phrases"]:
            print(f"  banned phrase: {checks['banned_phrases'][0]['sentence']!r}")
        if checks["untraced_numbers"]:
            print(f"  untraced numbers: {checks['untraced_numbers']}")

        # Log the exact prompt (system + user content) for auditability.
        log = paths["prompts_log"] / f"{sec['id']}.json"
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_text(json.dumps({
            "section": sec["id"],
            "packet": packet,
            "draft": text,
            "checks": checks,
            "used_llm": llm_used,
        }, indent=2, default=str), encoding="utf-8")

    print(f"[generate] {generated} section draft(s) written to {paths['review'] / 'sections'}. "
          "Approve/edit with: python -m pader.cli review-sections --approve all")
    return 0


def cmd_review_sections(args) -> int:
    paths = _paths(Path(args.out))
    review_dir = paths["review"]
    sections_dir = review_dir / "sections"
    if args.list:
        if sections_dir.exists():
            for path in sorted(sections_dir.glob("*.json")):
                payload = json.loads(path.read_text(encoding="utf-8"))
                print(f"  [{payload.get('status', '?')[:8]:8s}] {path.stem}")
        else:
            print("  (no section drafts yet; run the generate step)")
        return 0
    if args.approve:
        if not sections_dir.exists():
            print("[review-sections] no drafts; run generate first.")
            return 1
        ids = [p.stem for p in sorted(sections_dir.glob("*.json"))
               if args.approve == "all" or p.stem == args.approve]
        for sid in ids:
            set_section_status(sid, STATUS_APPROVED, review_dir)
            print(f"[review-sections] approved '{sid}'")
        return 0
    if args.flag:
        set_section_status(args.flag, STATUS_FLAGGED, review_dir)
        print(f"[review-sections] flagged '{args.flag}'")
        return 0
    print("usage: python -m pader.cli review-sections --list | --approve <id|all> | --flag <id>")
    return 1


def cmd_render(args) -> int:
    cfg = load_config(args.config)
    rc = get_report_type(cfg, args.rtype)
    paths = _paths(Path(args.out))
    analyses = load_all_analyses(paths["analysis"])
    if not analyses:
        print("[render] ERROR: no analyses found; run analyze first.")
        return 1
    approved_texts = approved_section_texts(paths["review"])

    manifest_path = paths["analysis"] / "_manifest.json"
    dataset_meta = {}
    if manifest_path.exists():
        dataset_meta = json.loads(manifest_path.read_text(encoding="utf-8")).get("dataset", {})

    llm_used = False
    log_dir = paths["prompts_log"]
    if log_dir.exists():
        for f in log_dir.glob("*.json"):
            if json.loads(f.read_text(encoding="utf-8")).get("used_llm"):
                llm_used = True
                break
    md = rendermod.render_report(cfg, args.rtype, analyses, approved_texts, dataset_meta, llm_used)
    out = rendermod.write_report(md, args.outfile)
    print(f"[render] report written to {out}")
    return 0


def cmd_run(args) -> int:
    """Full pipeline in one command."""
    if cmd_analyze(argparse.Namespace(input=args.input, config=args.config, out=args.out)) != 0:
        return 1
    if args.auto_approve:
        if cmd_review(argparse.Namespace(approve="all", flag=None, note="auto-approved (demo)", list=False, out=args.out)) != 0:
            return 1
    gen_args = argparse.Namespace(config=args.config, out=args.out, rtype=DEFAULT_RTYPE, no_llm=args.no_llm)
    if cmd_generate(gen_args) != 0:
        return 1
    if args.auto_approve:
        cmd_review_sections(argparse.Namespace(approve="all", flag=None, list=False, out=args.out))
    return cmd_render(argparse.Namespace(config=args.config, out=args.out, rtype=DEFAULT_RTYPE, outfile=args.outfile))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="pader", description="PADER report pipeline (Version 0)")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("analyze", help="load CSV -> deterministic analyses -> results store")
    p.add_argument("--input", default=DEFAULT_INPUT)
    p.add_argument("--config", default=cfgmod.DEFAULT_CONFIG_PATH)
    p.add_argument("--out", default=DEFAULT_OUT)
    p.set_defaults(func=cmd_analyze)

    p = sub.add_parser("review", help="gate #1: approve/flag analyses")
    p.add_argument("--list", action="store_true")
    p.add_argument("--approve")
    p.add_argument("--flag")
    p.add_argument("--note", default="")
    p.add_argument("--out", default=DEFAULT_OUT)
    p.set_defaults(func=cmd_review)

    p = sub.add_parser("generate", help="evidence packets -> section drafts -> gate #2")
    p.add_argument("--no-llm", action="store_true", help="use deterministic template drafts (no API call)")
    p.add_argument("--rtype", default=DEFAULT_RTYPE)
    p.add_argument("--config", default=cfgmod.DEFAULT_CONFIG_PATH)
    p.add_argument("--out", default=DEFAULT_OUT)
    p.set_defaults(func=cmd_generate)

    p = sub.add_parser("review-sections", help="gate #2: approve/flag generated section text")
    p.add_argument("--list", action="store_true")
    p.add_argument("--approve")
    p.add_argument("--flag")
    p.add_argument("--out", default=DEFAULT_OUT)
    p.set_defaults(func=cmd_review_sections)

    p = sub.add_parser("render", help="assemble approved sections -> report markdown")
    p.add_argument("--outfile", default=Path(DEFAULT_OUT) / "report_output.md")
    p.add_argument("--rtype", default=DEFAULT_RTYPE)
    p.add_argument("--config", default=cfgmod.DEFAULT_CONFIG_PATH)
    p.add_argument("--out", default=DEFAULT_OUT)
    p.set_defaults(func=cmd_render)

    p = sub.add_parser("run", help="analyze + review + generate + render in one command")
    p.add_argument("--input", default=DEFAULT_INPUT)
    p.add_argument("--config", default=cfgmod.DEFAULT_CONFIG_PATH)
    p.add_argument("--out", default=DEFAULT_OUT)
    p.add_argument("--outfile", default=Path(DEFAULT_OUT) / "report_output.md")
    p.add_argument("--auto-approve", action="store_true", help="approve all gates (demo mode)")
    p.add_argument("--no-llm", action="store_true", help="deterministic template drafts")
    p.set_defaults(func=cmd_run)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
