"""Data layer: load the raw ICSR file (CSV or XLSX), validate loudly, normalize, dedupe.

Returns two dataframes with the canonical schema (see schema.py):

    df     - row-level: one row per distinct reported reaction per case. Cells
             holding comma-separated reaction lists are exploded; each distinct
             MedDRA PT within a case becomes its own row (reaction-level counts
             count these rows).
    cases  - case-level: one row per unique safetyreportid. Case attributes are
             taken from the row with the highest safetyreportversion (follow-up
             versions supersede earlier ones); reactions/outcomes are the union
             of all distinct values reported for the case.

Value formats handled (this dataset is an XLSX with free-text-ish values):
    serious        -> 'serious' / 'not serious'  (also 1/0, yes/no)
    flags          -> 'yes' / 'no'  (also 1/0)
    sex            -> 'female' / 'male'  (also M/F, 1/2)
    onset age unit -> 'year'/'month'/'week'/'day' or FAERS codes 801-804;
                      '800' / blank means not specified -> unknown age
    receivedate    -> numeric YYYYMMDD or ISO / US dates

Failures on critical fields (safetyreportid, serious, receivedate) raise
DataValidationError with a descriptive message - never a silent pass.
"""

from __future__ import annotations

import hashlib
from datetime import datetime
from pathlib import Path

import pandas as pd

from .schema import (
    CRITICAL_COLUMNS,
    ONSET_AGE_UNIT_YEARS,
    OUTCOME_CODE_LABELS,
    OUTCOME_TEXT_LABELS,
    SchemaIssue,
    UNKNOWN_AGE_UNITS,
    map_columns,
)

TRUE_VALUES = {"1", "true", "yes", "y", "t", "serious"}
FALSE_VALUES = {"0", "false", "no", "n", "f", "", "not serious"}

SEX_LABEL_MAP = {
    "M": "M", "MALE": "M", "1": "M",
    "F": "F", "FEMALE": "F", "2": "F",
}


class DataValidationError(Exception):
    """Raised when the raw dataset is missing or malformed in a critical way."""


class Dataset:
    """Loaded, normalized dataset plus provenance metadata."""

    def __init__(
        self,
        rows: pd.DataFrame,
        cases: pd.DataFrame,
        source_file: str,
        sha256: str,
        issues: list[SchemaIssue],
    ):
        self.rows = rows
        self.cases = cases
        self.source_file = source_file
        self.sha256 = sha256
        self.issues = issues

    def metadata(self) -> dict:
        return {
            "source_file": self.source_file,
            "sha256": self.sha256,
            "row_count": int(len(self.rows)),
            "case_count": int(len(self.cases)),
        }


def file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _coerce_bool(series: pd.Series) -> pd.Series:
    """Coerce 1/0, True/False, Y/N/Yes/No, 'serious'/'not serious' into bool.

    Blank/NaN -> False. Unparseable values -> pd.NA so callers can fail loudly.
    """
    def one(v):
        if pd.isna(v):
            return False
        if isinstance(v, bool):
            return v
        if isinstance(v, (int, float)):
            return bool(v)
        s = str(v).strip().lower()
        if s in TRUE_VALUES:
            return True
        if s in FALSE_VALUES:
            return False
        return pd.NA
    return series.map(one).astype("boolean")


def _coerce_dates(series: pd.Series) -> pd.Series:
    """Parse receivedate into datetime.date. Handles ISO, US/EU formats, and
    numeric YYYYMMDD (as found in this dataset, e.g. 20241227)."""
    out = []
    for v in series:
        if pd.isna(v):
            out.append(pd.NaT)
            continue
        if isinstance(v, datetime):
            out.append(v.date())
            continue
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            v = int(v)
        s = str(v).strip()
        # A numeric YYYYMMDD like 20241227.0 (from an XLSX float cell).
        if s.endswith(".0") and s[:-2].isdigit():
            s = s[:-2]
        parsed = None
        for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%m/%d/%Y", "%d-%b-%Y", "%d-%m-%Y",
                    "%Y%m%d", "%b %d %Y", "%d %b %Y"):
            try:
                parsed = datetime.strptime(s, fmt)
                break
            except ValueError:
                continue
        out.append(parsed.date() if parsed else pd.NaT)
    return pd.Series(out, index=series.index, dtype="object")


def _coerce_onset_age_years(rows: pd.DataFrame) -> pd.Series:
    """Convert patient onset age to years using the unit column when present.

    Units may be FAERS codes (801-804) or plain words ('year', 'month', ...).
    A missing/unknown unit ('800', blank) means the age cannot be expressed in
    years reliably, so the row is counted under the Unknown age bucket instead
    of assuming a unit (assumptions would be invented data).
    """
    values = pd.to_numeric(rows["onsetage"], errors="coerce")
    if "onsetageunit" not in rows.columns:
        # No unit information at all: assume years and say so in the metadata.
        return values
    units = rows["onsetageunit"].map(lambda v: str(v).strip().lower() if pd.notna(v) else "")
    factors = units.map(
        lambda u: ONSET_AGE_UNIT_YEARS.get(u, float("nan"))
        if u not in UNKNOWN_AGE_UNITS else float("nan")
    )
    return values * factors


def _coerce_outcome(series: pd.Series) -> pd.Series:
    def one(v):
        if pd.isna(v):
            return "Unknown"
        s = str(v).strip().lower()
        if s in OUTCOME_CODE_LABELS:
            return OUTCOME_CODE_LABELS[s]
        if s in OUTCOME_TEXT_LABELS:
            return OUTCOME_TEXT_LABELS[s]
        return s.title()
    return series.map(one)


def _split_cell(v) -> list[str]:
    """Split a comma-separated multi-value cell into trimmed tokens."""
    if pd.isna(v):
        return []
    s = str(v).strip()
    if not s:
        return []
    return [t.strip() for t in s.split(",") if t.strip()]


def _read_raw(path: Path) -> pd.DataFrame:
    """Read CSV or XLSX as strings so downstream coercion is uniform."""
    if path.suffix.lower() == ".xlsx":
        return pd.read_excel(path, dtype=str).fillna("")
    if path.suffix.lower() in (".xls", ".ods"):
        raise DataValidationError(
            f"unsupported input format '{path.suffix}'; provide .csv or .xlsx"
        )
    return pd.read_csv(path, dtype=str, keep_default_na=False)


def load_csv(path: str | Path, validate_critical: bool = True) -> Dataset:
    """Load, validate, normalize and dedupe the raw dataset (CSV or XLSX)."""
    path = Path(path)
    if not path.exists():
        raise DataValidationError(f"input file not found: {path}")

    raw = _read_raw(path)
    raw.columns = [str(c) for c in raw.columns]

    mapping, issues = map_columns(list(raw.columns))

    missing = [c for c in CRITICAL_COLUMNS if c not in mapping.values()]
    if missing:
        found = ", ".join(sorted(mapping.values()))
        raise DataValidationError(
            f"critical column(s) missing: {missing}. "
            f"Recognized columns present: {found or '(none)'}. "
            "Fix the file headers or extend COLUMN_ALIASES in src/pader/schema.py."
        )

    df = raw.rename(columns=mapping)
    # keep only canonical columns
    canonical = [c for c in mapping.values()]
    df = df[canonical].copy()

    # --- loud validation of critical fields ---
    if validate_critical:
        bad_ids = df[df["safetyreportid"].astype(str).str.strip().eq("")]
        if len(bad_ids):
            raise DataValidationError(
                f"{len(bad_ids)} row(s) have an empty safetyreportid (first row index {bad_ids.index[0]})."
            )
        bad_dates = _coerce_dates(df["receivedate"]).isna()
        if bad_dates.any():
            n = int(bad_dates.sum())
            raise DataValidationError(
                f"{n} row(s) have an unparseable receivedate (e.g. '{df.loc[bad_dates, 'receivedate'].iloc[0]}')."
            )

    # --- normalization ---
    # Complete the canonical schema: optional columns default to empty so the
    # analysis engine always sees the same columns.
    for optional, default in (("pt", ""), ("outcome", "Unknown"), ("occurcountry", ""),
                              ("reportercountry", ""), ("sex", "U"), ("agegroup", ""),
                              ("onsetage", None), ("onsetageunit", ""),
                              ("safetyreportversion", "0")):
        if optional not in df.columns:
            df[optional] = default

    df["safetyreportid"] = df["safetyreportid"].astype(str).str.strip()
    df["safetyreportversion"] = pd.to_numeric(
        df["safetyreportversion"], errors="coerce"
    ).fillna(0).astype(int)
    df["serious"] = _coerce_bool(df["serious"])
    if validate_critical and df["serious"].isna().any():
        bad = df.loc[df["serious"].isna(), "serious"]
        raise DataValidationError(
            "serious column contains values that could not be parsed as boolean, "
            f"e.g. {bad.iloc[0]!r}."
        )
    df["serious"] = df["serious"].fillna(False).astype(bool)
    for col in (
        "fulfillexpeditecriteria",
        "seriousnessdeath", "seriousnesslifethreatening", "seriousnesshospitalization",
        "seriousnessdisabling", "seriousnesscongenitalanomali", "seriousnessother",
    ):
        if col in df.columns:
            df[col] = _coerce_bool(df[col]).fillna(False).astype(bool)

    df["receivedate"] = _coerce_dates(df["receivedate"])
    df["pt"] = df["pt"].map(lambda v: _split_cell(v) if pd.notna(v) else [])
    df["occurcountry"] = df["occurcountry"].astype(str).str.strip().str.upper()
    df["reportercountry"] = df["reportercountry"].astype(str).str.strip().str.upper()
    df["sex"] = (
        df["sex"].astype(str).str.strip().str.upper().map(lambda s: SEX_LABEL_MAP.get(s, "U"))
    )
    df["agegroup"] = df["agegroup"].astype(str).str.strip()

    df["onsetage_years"] = _coerce_onset_age_years(df)

    # --- reaction-level rows: explode multi-reaction cells ---
    # Each distinct PT within a case becomes one row; the outcome is paired
    # positionally from the (comma-separated) outcome cell. When a cell has
    # more reactions than outcomes, the unpaired reactions are recorded as
    # Unknown rather than inventing a value. Repeated outcome tokens within a
    # case (e.g. 'unknown,unknown') count once per reaction they annotate.
    outcome_tokens = df["outcome"].map(_split_cell)
    df["_outcome_tokens"] = outcome_tokens

    # Build reaction rows from the highest-version row of each case first, so
    # that when the same reaction appears in multiple follow-up versions with
    # different outcomes, the latest version's outcome wins (consistent with
    # the case-level dedupe convention below).
    df = df.sort_values("safetyreportversion", ascending=False, kind="stable")

    expanded: list[dict] = []
    for _, row in df.iterrows():
        pts = row["pt"]
        outs = row["_outcome_tokens"]
        for i, pt in enumerate(pts):
            out = _coerce_outcome(pd.Series([outs[i]]))[0] if i < len(outs) else "Unknown"
            expanded.append({
                "safetyreportid": row["safetyreportid"],
                "safetyreportversion": row["safetyreportversion"],
                "receivedate": row["receivedate"],
                "serious": row["serious"],
                "occurcountry": row["occurcountry"],
                "reportercountry": row["reportercountry"],
                "sex": row["sex"],
                "onsetage_years": row["onsetage_years"],
                "pt": pt,
                "outcome": out,
            })
    rows = pd.DataFrame(expanded, columns=[
        "safetyreportid", "safetyreportversion", "receivedate", "serious",
        "occurcountry", "reportercountry", "sex", "onsetage_years", "pt", "outcome",
    ])
    rows = rows.drop_duplicates(subset=["safetyreportid", "pt"], keep="first").reset_index(drop=True)

    # --- case-level: dedupe to unique safetyreportid ---
    # Convention (applied consistently everywhere): a case = unique
    # safetyreportid. Case attributes come from the row with the highest
    # safetyreportversion (later follow-ups supersede earlier versions);
    # reactions/outcomes are the union of all distinct values across the
    # case's rows.
    scalar_cols = [
        "safetyreportversion", "receivedate", "serious",
        "fulfillexpeditecriteria", "seriousnessdeath", "seriousnesslifethreatening",
        "seriousnesshospitalization", "seriousnessdisabling",
        "seriousnesscongenitalanomali", "seriousnessother",
        "occurcountry", "reportercountry", "sex", "onsetage_years",
    ]
    scalar_cols = [c for c in scalar_cols if c in df.columns]
    df_sorted = df.sort_values("safetyreportversion", ascending=False, kind="stable")
    cases = df_sorted.groupby("safetyreportid", sort=False)[scalar_cols].first().reset_index()

    reactions = (
        rows.groupby("safetyreportid", sort=False)["pt"]
        .agg(lambda s: sorted(set(s)))
        .reset_index(name="reactions")
    )
    outcomes = (
        rows.groupby("safetyreportid", sort=False)["outcome"]
        .agg(lambda s: sorted(set(s)))
        .reset_index(name="outcomes")
    )
    cases = cases.merge(reactions, on="safetyreportid", how="left").merge(
        outcomes, on="safetyreportid", how="left"
    )
    cases["reactions"] = cases["reactions"].apply(lambda v: v if isinstance(v, list) else [])
    cases["outcomes"] = cases["outcomes"].apply(lambda v: v if isinstance(v, list) else [])

    return Dataset(rows=rows, cases=cases, source_file=str(path), sha256=file_sha256(path), issues=issues)
