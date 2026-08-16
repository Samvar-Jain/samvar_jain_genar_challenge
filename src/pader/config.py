"""Report type config loader.

The report type config (report_config.yaml) declares, per report type:
  - which sections exist, in render order
  - which analyses each section needs (by analysis id)
  - which prompt template to use, and whether the section is LLM-written or
    rendered deterministically from analysis output

PADER is the first entry. Adding PSUR later is a config change, not a rewrite.
"""

from __future__ import annotations

from pathlib import Path

import yaml

DEFAULT_CONFIG_PATH = Path("report_config.yaml")


class ConfigError(Exception):
    pass


def load_config(path: str | Path = DEFAULT_CONFIG_PATH) -> dict:
    path = Path(path)
    if not path.exists():
        raise ConfigError(f"report config not found: {path}")
    with open(path, encoding="utf-8") as f:
        cfg = yaml.safe_load(f)
    _validate(cfg)
    return cfg


def _validate(cfg: dict) -> None:
    if "report_types" not in cfg or not isinstance(cfg["report_types"], dict):
        raise ConfigError("config must contain a 'report_types' mapping")
    for rtype, rc in cfg["report_types"].items():
        if "sections" not in rc or not isinstance(rc["sections"], list):
            raise ConfigError(f"report type '{rtype}' must declare a 'sections' list")
        for sec in rc["sections"]:
            if "id" not in sec or "title" not in sec:
                raise ConfigError(f"each section in '{rtype}' needs 'id' and 'title'")
            sec.setdefault("mode", "llm")
            sec.setdefault("analyses", [])
            sec.setdefault("prompt", None)
            if sec["mode"] == "llm" and not sec["prompt"]:
                raise ConfigError(f"LLM section '{sec['id']}' in '{rtype}' must declare a prompt template path")


def get_report_type(cfg: dict, name: str = "pader") -> dict:
    if name not in cfg["report_types"]:
        raise ConfigError(f"unknown report type '{name}'; available: {list(cfg['report_types'])}")
    return cfg["report_types"][name]
