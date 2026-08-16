# Version 1 — Design Doc (one page)

**Question this page answers:** *how much of Version 0 survives adding
PSUR/PBRER/DSUR/CSR unmodified?*

Answer: the data layer, the analysis engine, the review gates, the grounding
checks, and the renderer survive **unmodified**. The parts that change are the
config, the prompt templates, and (optionally) the analysis parameter
invocation — i.e. content, not machinery.

## What Version 0 already gets right

- **Analysis engine is report-agnostic.** All 14 functions operate on the
  canonical case/row dataframes, not on PADER. `by_age_group`, `top_reactions`,
  `trend_over_time`, `case_index`, … are the same analyses a PSUR or DSUR needs.
- **Report type is data, not code.** `report_config.yaml` declares sections,
  their required analysis ids, and their prompt templates. A PADER is just one
  entry.
- **Grounding is structural.** The evidence-packet path (approved-only →
  packet → LLM → checks → gate) is orthogonal to which report type is being
  produced.
- **Deterministic template sections** (Reporting Period, History of Actions,
  Case Index) show how non-prose sections plug into the same config.

## What Version 1 adds (picking one thread per the brief)

### A. Config-driven dependencies + reusable registry (core thread)

Add a second entry, e.g. `psur`, to `report_config.yaml` reusing the same
analysis ids:

```yaml
report_types:
  pader:   # unchanged
    ...
  psur:
    title: "Periodic Safety Update Report"
    product: "Bisoprolol"
    sections:
      - id: worldwide_marketing_authorization_status   # mode: template, new renderer hook
      - id: patient_exposure
        mode: llm
        prompt: "prompts/sections/psur_patient_exposure.md"
        analyses: [total_cases.v1, by_age_group.v1, by_sex.v1, by_country.v1]
      - id: serious_events
        mode: llm
        prompt: "prompts/sections/psur_serious_events.md"
        analyses: [serious_vs_nonserious.v1, seriousness_breakdown.v1, top_serious_reactions.v1]
      # ... trend_over_time, case_index reused unchanged
```

Change: config loader already validates sections; the template renderer needs
a registry hook for new `mode: template` section ids (one function per
template section, keyed by id — currently hardcoded `if/elif` in
`render.py::_render_template_section`). Estimated: ~half a day, no analysis
engine changes.

### B. Parameterized analyses (small, high value)

`top_reactions(n)` and `trend_over_time(n)` are currently fixed at
`n=10` / `n=2`. Add per-report-type parameters in the config:

```yaml
analyses:
  top_reactions: {n: 20}
```

The registry already passes `**params`; Version 0's `DEFAULT_ANALYSIS_PARAMS`
is the seam. The store records parameters per record, so versioning is intact.

### C. Versioned runs (dataset + analysis + prompt + model → report)

The store already persists analysis version, dataset sha256, and timestamp.
Add: prompt-template hashes and model name recorded in the manifest, and a
run-id stamped on the report header. Then "which report came from which
dataset/analysis/prompt/model" is queryable — the foundation for the
evaluation harness and for evidence tracing.

### D. Evidence tracing (sentence → analysis id)

Gate #2 files already link a section to its packet; packets link to analysis
ids. Add a per-sentence annotation pass: for each sentence, record which
packet values its numbers match (the regex lookup from `run_postgen_checks`
already computes this), and render clickable/reference-style citations in the
report (e.g. `[top_reactions.v1]`).

### E. Evaluation harness

Section 7 of the README, implemented: batch runner over N reports, automated
number-fidelity check (already exists as `run_postgen_checks`), banned-phrase
scan, section-contract checks, a regression set, and stratified human
sampling.

## Suggested sequence

1. Parameterized analyses (B) — touches the registry only, unblocks 2.
2. Second report type in config + template-section hook (A) — proves
   reusability end-to-end, per the brief's explicit ask.
3. Versioned run manifest (C) + evidence tracing (D) — auditability.
4. Evaluation harness (E) — makes scale the default, not an afterthought.

## Diagram

```mermaid
flowchart LR
    subgraph V0-core["Version 0 core — survives unchanged"]
        DL[Data layer] --> AE[Analysis registry]
        AE --> RS[(Results store)]
        G1[Gate #1] --> EPA[Packet assembler]
        EPA --> LLM[LLM generator]
        LLM --> CHK[Grounding checks]
        CHK --> G2[Gate #2]
        G2 --> RR[Renderer]
    end
    CFG[report_config.yaml<br/>pader + psur + ...] --> EPA
    CFG --> RR
    V1P[V1: parameterized analyses<br/>versioned runs, tracing, eval harness] -.-> AE
    V1P -.-> RS
    V1P -.-> RR
```
