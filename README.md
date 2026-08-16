# Evidence-Backed PADER Generation — Version 0 Prototype

A small system that turns a raw pharmacovigilance safety dataset (FAERS-style
ICSR rows) into a structured, evidence-backed **Periodic Adverse Drug
Experience Report (PADER)** for one product (Bisoprolol).

**The one rule that overrides every other design decision:** *the report can
only say what the data supports.* Every number in the output traces back to a
Python computation; the LLM never sees the raw CSV and never computes a count,
percentage, or ranking. The LLM's only job is to turn pre-approved numbers
into readable, neutral, regulatory-toned prose — one section at a time.

---

## How to run

Setup (once):

```bash
python -m venv --system-site-packages .venv        # reuse system pandas if present
.venv/Scripts/python -m pip install -r requirements.txt
```

Put the dataset at `data/Bisoprolol_icsr_sample_1068rows.xlsx` (the loader
accepts both `.csv` and `.xlsx`; see `data/README.md`). Then, one command:

```bash
export GEMINI_API_KEY=...   # Gemini (default provider)
bash run.sh                 # LLM narrative prose
bash run.sh --no-llm        # deterministic template drafts, no API key needed
```

The LLM provider is declared in `report_config.yaml` under `llm.provider`:
`"gemini"` (default, key from `GEMINI_API_KEY` or `GOOGLE_API_KEY`) or
`"anthropic"` (key from `ANTHROPIC_API_KEY`). Override the model with the
`GEMINI_MODEL` / `ANTHROPIC_MODEL` env vars.

Equivalent, step by step (what `run.sh` does under the hood):

```bash
export PYTHONPATH=src
python -m pader.cli analyze --input data/Bisoprolol_icsr_sample_1068rows.xlsx  # 1. data -> analyses
python -m pader.cli review --approve all                                       # 2. human gate #1
python -m pader.cli generate                                                   # 3. packets -> LLM drafts
python -m pader.cli review-sections --approve all                              # 4. human gate #2
python -m pader.cli render                                                     # 5. approved -> report
```

Outputs:

| Path | Contents |
|---|---|
| `outputs/report_output.md` | the generated report |
| `outputs/analysis/*.json` | versioned analysis store (audit trail) |
| `outputs/packets/*.json` | the exact evidence packets sent to the LLM |
| `outputs/prompts_log/*.json` | exact system + user prompt per section |
| `outputs/review/analyses/*.json` | human review gate #1 (approve/flag numbers) |
| `outputs/review/sections/*.json` | human review gate #2 (approve/edit/flag text) |

Tests:

```bash
.venv/Scripts/python -m pytest -q
```

> **Note on `outputs/`:** `outputs/` is gitignored (pipeline artifacts are
> regenerated with a run). The current `outputs/report_output.md` was generated
> from the real dataset (`data/Bisoprolol_icsr_sample_1068rows.xlsx`) in
> template mode (`--no-llm`). Every figure in it was cross-checked against an
> independent pandas recomputation of the raw file. Re-run `bash run.sh` with a
> `GEMINI_API_KEY` (or `ANTHROPIC_API_KEY`) set to replace the template prose
> with LLM narrative.

---

## Architecture

```mermaid
flowchart LR
    CSV[Raw ICSR CSV] --> DL[Data Layer<br/>load, validate loudly, dedupe]
    DL --> AE[Analysis Engine<br/>pure deterministic functions]
    AE --> RS[(Analysis results store<br/>versioned JSON)]
    RS --> G1{Human gate #1<br/>approve / flag}
    G1 -- approved --> EPA[Evidence packet assembler<br/>per section, config-driven]
    G1 -- flagged --> X1[blocked]
    EPA --> LLM[LLM section generator<br/>one call per section, computes nothing]
    LLM --> G2{Human gate #2<br/>approve / edit / flag}
    G2 -- approved --> RR[Report renderer<br/>Markdown]
    G2 -- flagged --> X2[blocked]
    CFG[report_config.yaml<br/>report-type config] -.-> EPA
    CFG -.-> RR
```

Pipeline stages (built in this order, per the spec):

1. **Data layer** (`src/pader/data_layer.py`) — loads the file (CSV or XLSX),
   maps raw headers to a canonical schema, coerces dates/bools/ages, and
   **fails loudly** on missing or malformed critical fields (`safetyreportid`,
   `serious`, `receivedate`). It normalizes this dataset's quirks: word values
   (`'serious'/'not serious'`, `'female'/'male'`, `'yes'/'no'`), numeric
   YYYYMMDD dates, comma-separated multi-value reaction/outcome cells, and
   onset-age units as words or codes. Dedupes to case level: a *case* is a
   unique `safetyreportid`, with case attributes taken from the highest
   `safetyreportversion` row (follow-ups supersede); reaction-level counts
   count each distinct reported reaction per case (cells are exploded). This
   single convention is applied everywhere.
2. **Analysis engine** (`src/pader/analysis.py`) — 14 small, pure,
   deterministic functions (`reporting_period`, `total_cases`,
   `serious_vs_nonserious`, `seriousness_breakdown`, `by_age_group`,
   `by_sex`, `by_country`, `country_field_consistency`, `top_reactions`,
   `top_serious_reactions`, `outcomes_breakdown`, `alert_cases_summary`,
   `trend_over_time`, `case_index`), each returning a stable record with a
   unique analysis id (`<name>.v<version>`) and a registry for reuse.
3. **Analysis results store** (`src/pader/store.py`) — each analysis is
   persisted as JSON with id, function name/version, dataset fingerprint
   (filename + sha256 + row/case counts), and timestamp. This is the audit
   trail: every report number can be traced to one of these files.
4. **Human review gate #1** (`src/pader/review.py`) — one JSON file per
   analysis; a human (or the CLI: `pader review --approve <id|all>`) marks each
   analysis `approved` / `flagged`. Flagged and unapproved analyses never reach
   the LLM. If the dataset changes (different sha256), all approvals are
   automatically invalidated.
5. **Evidence packet assembler** (`src/pader/evidence.py`) — for each section,
   looks up the analyses it needs in `report_config.yaml`, pulls *only approved*
   results, and packages them with a short section-specific instruction block.
   The raw CSV and the full analysis store are never passed to the LLM.
6. **LLM section generator** (`src/pader/llm.py`) — one API call per section at
   `temperature=0`, via the provider declared in config (`gemini` default,
   `anthropic` also supported). System prompt is minimal and stable; the
   per-call user content is the evidence packet. A deterministic template
   fallback (`--no-llm`) drafts the same sections from the packet when no API
   key is set — labeled as template drafts.
7. **Human review gate #2** — same pattern applied to generated text:
   approve / edit / flag before a section can be rendered. Post-generation
   checks (banned conclusion-language, number traceability) run automatically
   and can pre-flag a draft.
8. **Report renderer** (`src/pader/render.py`) — assembles approved sections
   into Markdown in the section order from the starter guide, plus a
   deterministic Data Notes appendix that documents pipeline assumptions.

A report-type config (`report_config.yaml`) declares which sections exist,
which analyses each section needs, and which prompt template to use. **PADER is
the first entry** — adding PSUR later is a config change, not a rewrite (see
the Version 1 design doc).

---

## Where AI is used vs. deterministic code — and why

| Stage | Deterministic (Python) | AI (LLM) |
|---|---|---|
| Load, validate, dedupe | ✅ | — |
| Every count, percentage, ranking, date range, trend series | ✅ | — |
| Seriousness / demographics / country / outcome breakdowns | ✅ | — |
| Case index table (1,024 rows) | ✅ (rendered directly) | — |
| Reporting Period, History of Actions | ✅ (templates) | — |
| Narrative prose for the 5 analytical sections | — | ✅ (writes prose only) |

**Why this split:** the correctness of a regulatory report lives in its
numbers. Arithmetic is cheap for Python and unreliable when delegated to an
LLM, so all of it happens in the analysis engine before the LLM is involved.
Prose is where a language model adds value — turning "4 (80.0%) of 5 cases
were serious" into neutral, regulatory-toned sentences — and it is also where
it is most dangerous, so it is constrained three ways: the LLM only receives
approved numbers, a strict system prompt forbids computing or concluding, and
post-generation checks re-verify what it wrote.

The deliberate cost of this design: the LLM cannot add context it wasn't given,
cannot smooth over gaps, and cannot flag anomalies. That is exactly the point —
interpretation is a **human reviewer's job** (gate #1 for numbers, gate #2 for
text), never the model's.

### System-vs-dynamic prompt split

- **System prompt** (`prompts/system.md`) — minimal, stable, identical for
  every call: "draft one section of a regulatory safety report from
  pre-approved data; never state a number not given to you; never draw a
  causal or safety conclusion." It also encodes the three-tier discipline
  (observed data / derived analysis / interpretation) and forbids tier 3.
- **Dynamic content** — the per-section evidence packet (instructions +
  approved numbers), assembled by `evidence.py` from the config. All
  section-specific guidance lives in the packet, not the system prompt, so the
  system prompt never changes when a new report type or section is added.

---

## The actual prompts / context templates

All prompts are in `prompts/` and shown verbatim below.

### System prompt (`prompts/system.md`)

> You are drafting one section of a regulatory safety report (a Periodic
> Adverse Drug Experience Report) from pre-approved, pre-computed data.
>
> Rules:
> 1. Never state a number that is not given to you in the evidence packet.
>    You do no arithmetic: no summing, no averaging, no percentage calculation.
> 2. Only two kinds of statements are allowed:
>    - Observed data: "143 cases reported headache."
>    - Derived analysis: "Headache was the most frequently reported reaction."
>      (still just describing the data)
> 3. Never produce interpretation or judgment: no causality claims, no safety
>    conclusions, no risk assessments, no recommendations. If the data would
>    need a human judgment call, leave it out.
> 4. Use a neutral, regulatory tone. Write in complete, professional prose.
>    Do not use markdown headings, bullets, or tables unless asked.
> 5. If the packet says a piece of information is unavailable, say so plainly
>    rather than guessing.

### Evidence packet (user content, one per section)

This is the actual artifact sent to the LLM as the user message. Built by
`evidence.py`, stored in `outputs/packets/`. Example (narrative summary,
abridged):

```json
{
  "section": "narrative_summary",
  "section_title": "Narrative Summary and Analysis",
  "evidence": {
    "reporting_period.v1": {"start": "2024-12-27", "end": "2025-12-26", "span_days": 364, "distinct_months": 13},
    "total_cases.v1": {"total_cases": 1024, "total_rows": 3429},
    "serious_vs_nonserious.v1": {
      "total_cases": 1024,
      "serious_cases": {"count": 1023, "pct": 99.9},
      "non_serious_cases": {"count": 1, "pct": 0.1}
    },
    "top_reactions.v1": {
      "reactions": [
        {"term": "Acute kidney injury", "count": 80, "pct": 2.3},
        {"term": "Drug ineffective", "count": 54, "pct": 1.6}
      ]
    }
  },
  "instructions": "Write the \"Narrative Summary and Analysis\" section of the
    report. Summarize ONLY the figures in the evidence packet: ... State counts
    exactly as given. You do no arithmetic. Do not infer safety conclusions not
    present in the data. Do not state or imply causality. ... Neutral,
    regulatory tone. No markdown headings or bullets."
}
```

Section-specific instruction blocks live in
`prompts/sections/{narrative_summary,summary_analysis_of_cases,reaction_analysis,serious_cases_15day,trends}.md` —
each is the "instructions" portion of the packet above.

### LLM call shape

```python
# Gemini (default; google-genai SDK)
client.models.generate_content(
    model=model,
    contents=packet_json,
    config=genai.types.GenerateContentConfig(
        system_instruction=SYSTEM_PROMPT,       # stable, minimal
        max_output_tokens=900, temperature=0,
    ),
)

# Anthropic
client.messages.create(
    model=model, max_tokens=900, temperature=0,
    system=SYSTEM_PROMPT,                       # stable, minimal
    messages=[{"role": "user", "content": packet_json}],
)
```

The exact system prompt + user content per section is logged to
`outputs/prompts_log/<section>.json` for auditability.

---

## How grounding is enforced

Three layers, in order:

1. **By construction.** The LLM receives only the evidence packet: approved
   analysis outputs, nothing else. It cannot write a number it was not given.
2. **By instruction.** The system prompt forbids arithmetic and
   interpretation, and encodes the observed / derived / interpretation tier
   split (tier 3 is the human reviewer's job).
3. **By automated post-generation checks** (`review.py::run_postgen_checks`),
   run on every draft before it can be approved:
   - **Number traceability:** every standalone number in the generated text
     must appear as a value in that section's evidence packet. Violations are
     listed in the gate #2 file and force the draft into `flagged` status.
   - **Banned conclusion-language scanner:** sentences containing
     "confirms", "no safety concern", "causal", "signal", "proves",
     "demonstrates", "likely due to", etc. are flagged for extra human
     scrutiny. These are exactly the tier-3 phrases the model must not write.

A number in the final report can therefore be traced back: sentence →
gate #2 draft → evidence packet → analysis store record (`<name>.v1.json`)
→ the deterministic Python function that computed it. The Data Notes appendix
in the report records the dataset fingerprint (filename, row/case counts,
sha256) so the chain is anchored to a specific input.

---

## How we'd evaluate this at scale (1,000 generated reports)

A layered harness, from cheapest to most expensive:

1. **Automated number fidelity** — regex-extract every number from each
   generated section and verify it exactly matches a value in that section's
   approved evidence packet (the same check as `run_postgen_checks`, run over
   all 1,000 reports). Any mismatch fails the report. This is the non-negotiable
   gate: it directly tests "the report only says what the data supports."
2. **Banned-phrase / conclusion-language scan** — the scanner above, applied
   globally; any hit routes the section to the sampling pool.
3. **Section contract checks** — per section: required content presence (did
   the narrative mention total cases and the serious split?), length bounds,
   and that template sections (case index row count = `case_index.v1` count)
   rendered fully.
4. **Regression set** — a fixed set of ~50 sections with known-correct expected
   numbers (from real historical runs). Re-run whenever prompts, model, or
   analysis code changes; any drift fails CI.
5. **Human spot-check sampling** — a reviewer samples N% of generated
   sections per run (stratified across sections and models), scoring tone,
   accuracy, and absence of interpretation. Sampling is targeted at reports
   that already tripped checks 1–3, not purely random.

Checks 1–3 are already implemented as `review.py::run_postgen_checks` and
generalize directly; the harness would add batch orchestration and the
regression set.

---

## Known limitations (Version 0)

- **SOC unavailable:** the dataset has no System Organ Class field, so all
  reaction analyses are at MedDRA Preferred Term level; the report states this
  rather than inventing groupings.
- **Expectedness out of scope:** no product label/CCDS supplied, so
  labelled/unlabelled assessment is explicitly not made.
- **History of actions:** no such data was provided; the report states this
  explicitly and never invents an action.
- **Single dedup convention:** a case = unique `safetyreportid`; case
  attributes come from the highest `safetyreportversion` row, and
  reaction-level counts count each distinct reported reaction per case
  (comma-separated cells are exploded). Applied everywhere. No attempt to
  merge duplicate cases across rows beyond that.
- **Outcome pairing:** outcomes are paired positionally to reactions from the
  comma-separated outcome cell; reactions without a paired outcome are
  recorded as Unknown. Only 6/1,068 rows have unequal reaction/outcome counts,
  so this affects at most a handful of rows and is documented in the report.
- **Country field choice:** `occurcountry` is primary; `reportercountry`
  secondary; mismatches are reported as a data-quality note, not corrected
  (1 case differs after version dedupe).
- **Age:** bucketed from numeric onset age converted to years via the
  onset-age unit field (words or codes). Missing or not-specified units
  (`800`/blank) are counted under Unknown — no unit is assumed; the
  mostly-blank `patient_patientagegroup` field is unused.
- **Templates, not prose, for some sections:** Reporting Period, History of
  Actions, and the 1,000+ row Case Index render deterministically from
  analysis output — an LLM adds nothing there and risks table corruption.
- **Post-gen number check is a heuristic** (substring-level lookup against the
  packet); it catches invented numbers but a determined model could still
  produce a value that coincidentally appears in the packet. It is a flagging
  aid, not a proof — human review remains the authority.
- **No RAG, no agents, no infra:** this is a lookup/aggregation problem; a
  plain function-calling pipeline is deliberately used.
- **LLM path is untested in this environment** (no API key available); the
  deterministic fallback path is fully tested. Provider wiring (Gemini +
  Anthropic) is unit-tested at the error-message level.

---

## Version 1

A one-page design doc (`version1/version1_design.md`) covers how Version 0 evolves
to support additional report types (PSUR/PBRER/DSUR/CSR) with config-only
changes, versioned runs (dataset + analysis + prompt + model → report), and
evidence tracing.

## Deliverable notes

- Input data: `data/Bisoprolol_icsr_sample_1068rows.xlsx` (not committed; data
  is synthetic/derived-public, exercise-only, no redistribution).
- Report: `outputs/report_output.md` (generated from the real dataset;
  template-mode narrative).
- Prompts: `prompts/` (system prompt + per-section templates).
- Tests: `tests/` — 39 tests covering the data layer (both FAERS-style and
  real-format fixtures), the evidence packet gating, and every analysis
  function with hand-computed expected values.
