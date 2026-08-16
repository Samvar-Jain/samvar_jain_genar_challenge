#!/usr/bin/env bash
# One-command run of the full PADER pipeline (Version 0).
#
#   bash run.sh                    # LLM prose (default provider Gemini: needs GEMINI_API_KEY or GOOGLE_API_KEY)
#   bash run.sh --no-llm           # deterministic template drafts, no API key
#
# Outputs:
#   outputs/report_output.md       the generated report
#   outputs/analysis/              versioned analysis store (grounding audit trail)
#   outputs/packets/               evidence packets actually sent to the LLM
#   outputs/prompts_log/           exact prompts per section
#   outputs/review/                human review gates (#1 analyses, #2 sections)
set -euo pipefail
cd "$(dirname "$0")"

INPUT="${INPUT:-data/Bisoprolol_icsr_sample_1068rows.xlsx}"

if [ ! -f "$INPUT" ]; then
  echo "Input dataset not found: $INPUT"
  echo "Place the real dataset at $INPUT (CSV or XLSX, see data/README.md)."
  exit 1
fi

if [ -x ".venv/Scripts/python" ]; then
  PY=".venv/Scripts/python"
else
  PY="python"
fi

export PYTHONPATH="${PYTHONPATH:+$PYTHONPATH:}src"
$PY -m pader.cli run --input "$INPUT" --auto-approve "$@"
echo
echo "Done. Report: outputs/report_output.md"
