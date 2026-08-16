"""Canonical (post-normalization) schema for the pipeline.

The raw CSV arrives with FAERS-style column names. The data layer maps raw
names -> canonical snake_case names below, so the analysis engine only ever
sees one stable schema. All critical columns are validated loudly.

Canonical columns:
    safetyreportid            str      unique case identifier (critical)
    serious                   bool     case-level seriousness flag (critical)
    receivedate               date     report received date (critical)
    fulfillexpeditecriteria   bool     meets 15-day expedited reporting criteria
    seriousnessdeath          bool     non-mutually-exclusive seriousness sub-flag
    seriousnesslifethreatening bool
    seriousnesshospitalization bool
    seriousnessdisabling      bool
    seriousnesscongenitalanomali bool
    seriousnessother          bool
    pt                        str      MedDRA Preferred Term (reaction-level)
    occurcountry              str      country of occurrence (primary country field)
    reportercountry           str      primary source reporter country (secondary)
    agegroup                  str      FAERS age group field (mostly blank in this dataset)
    onsetage                  float    patient onset age in YEARS (computed; None if unknown)
    sex                       str      M / F / U
    outcome                   str      reaction outcome label (reaction-level)
"""

from __future__ import annotations

from dataclasses import dataclass

# Raw column name (lowercased/stripped) -> canonical column name.
# The loader normalizes each raw header with _normalize_header() before lookup.
COLUMN_ALIASES: dict[str, str] = {
    "safetyreportid": "safetyreportid",
    "safetyreportversion": "safetyreportversion",
    "serious": "serious",
    "receivedate": "receivedate",
    "fulfillexpeditecriteria": "fulfillexpeditecriteria",
    "seriousnessdeath": "seriousnessdeath",
    "seriousnesslifethreatening": "seriousnesslifethreatening",
    "seriousnesshospitalization": "seriousnesshospitalization",
    "seriousnessdisabling": "seriousnessdisabling",
    "seriousnesscongenitalanomali": "seriousnesscongenitalanomali",
    "seriousnessother": "seriousnessother",
    "patient_reaction_reactionmeddrapt": "pt",
    "reactionmeddrapt": "pt",
    "occurcountry": "occurcountry",
    "primarysource_reportercountry": "reportercountry",
    "reportercountry": "reportercountry",
    "patient_patientagegroup": "agegroup",
    "patientagegroup": "agegroup",
    "patient_patientonsetage": "onsetage",
    "patientonsetage": "onsetage",
    "patient_patientonsetageunit": "onsetageunit",
    "patientonsetageunit": "onsetageunit",
    "patient_patientsex": "sex",
    "patientsex": "sex",
    "patientreactionreactionoutcome": "outcome",
    "patient_reaction_reactionoutcome": "outcome",
    "reactionoutcome": "outcome",
}

# Columns the pipeline refuses to run without (missing column or unparseable values -> hard error).
CRITICAL_COLUMNS = ("safetyreportid", "serious", "receivedate")

# Onset-age unit -> years conversion factor.
# FAERS numeric codes (801=year, 802=month, 803=week, 804=day) and the plain
# word forms used in this dataset ("year", "month", "week", "day").
# FAERS code 800 means "not specified" and is treated as unknown age.
ONSET_AGE_UNIT_YEARS = {
    "801": 1.0,      # Year
    "802": 1 / 12.0,  # Month
    "803": 1 / 52.1429,  # Week
    "804": 1 / 365.25,  # Day
    "year": 1.0,
    "month": 1 / 12.0,
    "week": 1 / 52.1429,
    "day": 1 / 365.25,
}

# Unit values that mean "not specified". Rows with these (or a blank unit) are
# counted under the Unknown age bucket rather than assuming a unit.
UNKNOWN_AGE_UNITS = {"800", "", "unknown", "not specified"}

# FAERS reaction outcome codes -> labels (per MedDRA/FAERS conventions).
OUTCOME_CODE_LABELS = {
    "1": "Recovered/resolved",
    "2": "Recovering/resolving",
    "3": "Not recovered/not resolved",
    "4": "Recovered/resolved with sequelae",
    "5": "Fatal",
    "6": "Unknown",
}

# Plain-text outcome labels as written in this dataset (lowercased for lookup).
OUTCOME_TEXT_LABELS = {
    "recovered/resolved": "Recovered/resolved",
    "recovering/resolving": "Recovering/resolving",
    "not recovered/not resolved": "Not recovered/not resolved",
    "not recovered/not resolved/ongoing": "Not recovered/not resolved",
    "recovered/resolved with sequelae": "Recovered/resolved with sequelae",
    "fatal": "Fatal",
    "unknown": "Unknown",
    "": "Unknown",
}

SERIOUSNESS_FLAGS = (
    "seriousnessdeath",
    "seriousnesslifethreatening",
    "seriousnesshospitalization",
    "seriousnessdisabling",
    "seriousnesscongenitalanomali",
    "seriousnessother",
)

AGE_BUCKETS = ["<18", "18-44", "45-64", "65-74", "75+", "Unknown"]

SEX_LABELS = {"M": "Male", "F": "Female", "U": "Unknown"}


def normalize_header(name: str) -> str:
    """Lowercase + strip a raw CSV header for alias lookup."""
    return str(name).strip().lower().replace("-", "_")


@dataclass
class SchemaIssue:
    kind: str  # "missing_critical" | "malformed_critical" | "unmapped_column"
    column: str
    detail: str


def map_columns(raw_columns: list[str]) -> tuple[dict[str, str], list[SchemaIssue]]:
    """Map raw headers to canonical names.

    Returns (canonical_by_raw, issues). Unmapped raw columns are kept in the
    dataframe but ignored by the analysis engine (recorded as issues).
    """
    mapping: dict[str, str] = {}
    issues: list[SchemaIssue] = []
    for raw in raw_columns:
        key = normalize_header(raw)
        if key in COLUMN_ALIASES:
            mapping[raw] = COLUMN_ALIASES[key]
        else:
            issues.append(SchemaIssue("unmapped_column", raw, "column not in alias map; kept but unused"))
    return mapping, issues
