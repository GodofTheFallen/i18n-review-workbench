#!/usr/bin/env python3
"""Unified configuration loader for i18n-review-workbench."""

from __future__ import annotations

import copy
import json
import os
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent

DEFAULT_CONFIG: dict[str, Any] = {
    "project_name": "Sample App",
    "workbench_title": "i18n Review Workbench",
    "source_locale": "en",
    "target_locale": "zh-CN",
    "target_language_name": "简体中文",
    "translators": "Contributor",
    "source_json": "examples/sample_en.json",
    "sync_targets": ["data/output/zh-CN.json"],
    "reference_dict_json": "data/reference_dict.json",
    "state_json": "data/review_state.json",
    "glossary_json": "data/glossary.json",
    "auth_json": "data/auth.json",
    "backups_dir": "data/backups",
    "batches_dir": "data/batches",
    "public_url": "",
    "export_meta_fields": {
        "_language": "简体中文",
        "_translators": "Contributor",
    },
    "skip_source_key_prefixes": ["_"],
    "validation": {
        "placeholder_regex": r"\{\d+\}",
        "named_placeholder_regex": r"\{[A-Za-z_][A-Za-z0-9_]*\}",
        "allow_omitting_attached_suffix_placeholders": True,
        "attached_suffix_regex": r"[A-Za-z](\{\d+\})",
        "layout_symbols": ["·", "›", "✓", "▶", "×", "→", "★"],
        "check_leading_trailing_spaces": True,
    },
    "keep_original_patterns": [r"^\^", r"^https?://"],
    "keep_original_exact": [],
    "date_format_defaults": {},
    "glossary_kinds": [
        {"id": "project", "label": "项目专有术语"},
        {"id": "official", "label": "官方参考术语"},
    ],
    "modules": [],
    "audit_ignore_exact_keys": [],
}


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict) and k != "export_meta_fields" and k != "date_format_defaults":
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def resolve_path(cfg: dict[str, Any], raw: str | Path) -> Path:
    """Resolve a path relative to the workbench root directory."""
    p = Path(raw)
    if p.is_absolute():
        return p
    root = Path(cfg.get("_root", ROOT))
    return (root / p).resolve()


def load_project_config(
    config_path: Path | str | None = None,
    root: Path | None = None,
) -> dict[str, Any]:
    """Load config following priority: explicit arg -> I18N_WB_CONFIG -> config.json -> config.example.json -> defaults."""
    base_root = Path(root).resolve() if root is not None else ROOT
    chosen: Path | None = None

    if config_path:
        chosen = Path(config_path)
        if not chosen.is_absolute():
            chosen = (base_root / chosen).resolve()
        if not chosen.exists():
            raise FileNotFoundError(f"Config file not found: {chosen}")
    else:
        env_path = os.environ.get("I18N_WB_CONFIG", "").strip()
        if env_path:
            ep = Path(env_path)
            if not ep.is_absolute():
                ep = (base_root / ep).resolve()
            if not ep.exists():
                raise FileNotFoundError(f"I18N_WB_CONFIG file not found: {ep}")
            chosen = ep
        elif (base_root / "config.json").exists():
            chosen = base_root / "config.json"
        elif (base_root / "config.example.json").exists():
            chosen = base_root / "config.example.json"

    cfg = copy.deepcopy(DEFAULT_CONFIG)
    if chosen is not None:
        raw = json.loads(chosen.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise ValueError(f"Config JSON must be an object: {chosen}")
        # If user sets export_meta_fields explicitly (even {}), honor it verbatim
        cfg = _deep_merge(cfg, raw)
        cfg["_config_path"] = str(chosen)
    else:
        cfg["_config_path"] = ""

    cfg["_root"] = str(base_root)
    return cfg


def get_public_project_info(cfg: dict[str, Any]) -> dict[str, Any]:
    """Return safe UI metadata exposed via /api/overview."""
    return {
        "project_name": cfg.get("project_name", "Sample App"),
        "workbench_title": cfg.get("workbench_title", "i18n Review Workbench"),
        "source_locale": cfg.get("source_locale", "en"),
        "target_locale": cfg.get("target_locale", "zh-CN"),
        "target_language_name": cfg.get("target_language_name", "简体中文"),
        "translators": cfg.get("translators", "Contributor"),
        "glossary_kinds": cfg.get("glossary_kinds", DEFAULT_CONFIG["glossary_kinds"]),
        "sync_target_names": [Path(p).name for p in cfg.get("sync_targets", [])],
    }
