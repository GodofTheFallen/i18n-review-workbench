#!/usr/bin/env python3
"""Validation and atomic key-order-preserving JSON export/sync helpers."""

from __future__ import annotations

import json
import os
import re
from collections import Counter, OrderedDict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

DEFAULT_PLACEHOLDER_RE = re.compile(r"\{\d+\}")
DEFAULT_NAMED_PLACEHOLDER_RE = re.compile(r"\{[A-Za-z_][A-Za-z0-9_]*\}")
DEFAULT_ATTACHED_SUFFIX_RE = re.compile(r"[A-Za-z](\{\d+\})")
DEFAULT_LAYOUT_SYMBOLS = ["·", "›", "✓", "▶", "×", "→", "★"]

# Backward-compatible aliases
PLACEHOLDER_RE = DEFAULT_PLACEHOLDER_RE
ATTACHED_SUFFIX_RE = DEFAULT_ATTACHED_SUFFIX_RE
LAYOUT_SYMBOLS = DEFAULT_LAYOUT_SYMBOLS


def _compile_validation_rules(validation_config: dict[str, Any] | None = None) -> dict[str, Any]:
    vc = validation_config or {}
    return {
        "placeholder_re": re.compile(vc.get("placeholder_regex", r"\{\d+\}")),
        "named_placeholder_re": re.compile(vc.get("named_placeholder_regex", r"\{[A-Za-z_][A-Za-z0-9_]*\}")),
        "allow_attached_suffix": bool(vc.get("allow_omitting_attached_suffix_placeholders", True)),
        "attached_suffix_re": re.compile(vc.get("attached_suffix_regex", r"[A-Za-z](\{\d+\})")),
        "layout_symbols": list(vc.get("layout_symbols", DEFAULT_LAYOUT_SYMBOLS)),
        "check_spaces": bool(vc.get("check_leading_trailing_spaces", True)),
    }


def extract_placeholders(text: str, pattern: re.Pattern[str] = DEFAULT_PLACEHOLDER_RE) -> list[str]:
    """Return sorted positional placeholder tokens like ['{0}', '{1}'], preserving multiplicity."""
    return sorted(pattern.findall(text))


def _placeholders_match(
    en: str,
    zh: str,
    placeholder_re: re.Pattern[str],
    allow_attached_suffix: bool,
    attached_suffix_re: re.Pattern[str],
) -> bool:
    """Validate positional placeholders, optionally allowing omitted word-attached English suffix tokens."""
    en_ph = extract_placeholders(en, placeholder_re)
    zh_ph = extract_placeholders(zh, placeholder_re)
    if en_ph == zh_ph:
        return True
    if not allow_attached_suffix:
        return False
    optional_tokens = set(attached_suffix_re.findall(en))
    if not optional_tokens:
        return False
    en_cnt = Counter(en_ph)
    zh_cnt = Counter(zh_ph)
    for tok, cnt in zh_cnt.items():
        if cnt > en_cnt.get(tok, 0):
            return False
    for tok, cnt in en_cnt.items():
        if tok not in optional_tokens and zh_cnt.get(tok, 0) != cnt:
            return False
    return True


def validate_entry(
    en: str,
    zh: str,
    keep_en: bool = False,
    validation_config: dict[str, Any] | None = None,
) -> dict[str, list[str]]:
    """Validate a single translation entry against placeholder, newline, symbol, and spacing rules."""
    errors: list[str] = []
    warnings: list[str] = []

    if keep_en or not zh:
        return {"errors": errors, "warnings": warnings}

    rules = _compile_validation_rules(validation_config)
    en_ph = extract_placeholders(en, rules["placeholder_re"])
    zh_ph = extract_placeholders(zh, rules["placeholder_re"])
    if not _placeholders_match(
        en,
        zh,
        rules["placeholder_re"],
        rules["allow_attached_suffix"],
        rules["attached_suffix_re"],
    ):
        errors.append(f"占位符不匹配: 原文 {en_ph} vs 译文 {zh_ph}")

    # Named formula/template placeholders like {BaseRate}
    en_named = sorted(rules["named_placeholder_re"].findall(en))
    zh_named = sorted(rules["named_placeholder_re"].findall(zh))
    if en_named != zh_named and (en_named or zh_named):
        errors.append(f"命名占位符不匹配: 原文 {en_named} vs 译文 {zh_named}")

    en_nl = en.count("\n")
    zh_nl = zh.count("\n")
    if en_nl != zh_nl:
        errors.append(f"换行符 \\n 数量不一致: 原文 {en_nl} vs 译文 {zh_nl}")

    for sym in rules["layout_symbols"]:
        if sym in en and sym not in zh:
            if sym in ("·", "›"):
                warnings.append(f"缺少布局分隔符 '{sym}'")
            else:
                warnings.append(f"缺少符号 '{sym}'")

    if rules["check_spaces"]:
        if en.startswith(" ") and not zh.startswith(" "):
            warnings.append("原文以空格开头（可能是拼接片段），译文缺少前导空格")
        if en.endswith(" ") and not zh.endswith(" "):
            warnings.append("原文以空格结尾（可能是拼接片段），译文缺少末尾空格")

    return {"errors": errors, "warnings": warnings}


def build_export_dict(
    en_keys_ordered: list[str],
    entries_map: dict[str, dict[str, Any]],
    meta: dict[str, str],
    export_meta_fields: dict[str, str] | None = None,
    validation_config: dict[str, Any] | None = None,
) -> OrderedDict[str, str]:
    """Build an ordered dict matching source key order and case sensitivity."""
    out: OrderedDict[str, str] = OrderedDict()

    if export_meta_fields is None:
        # Backward-compatible default when caller doesn't pass explicit export_meta_fields
        out["_language"] = str(meta.get("_language", "简体中文"))
        out["_translators"] = str(meta.get("_translators", "Contributor"))
    else:
        for mk, mv in export_meta_fields.items():
            # Allow state meta override when key exists in meta
            if mk in meta and meta[mk]:
                out[mk] = str(meta[mk])
            else:
                out[mk] = str(mv)

    for key in en_keys_ordered:
        entry = entries_map.get(key)
        if not entry:
            out[key] = ""
            continue
        keep_en = bool(entry.get("keep_en", False))
        status = entry.get("status", "untranslated")
        zh = entry.get("zh", "")
        if keep_en or status == "untranslated" or not isinstance(zh, str) or not zh:
            out[key] = ""
            continue
        check = validate_entry(key, zh, keep_en=False, validation_config=validation_config)
        if check["errors"]:
            out[key] = ""
        else:
            out[key] = zh

    return out


def atomic_write_utf8(target: Path, content: str) -> None:
    """Atomically write UTF-8 text without BOM using a temp file in the same directory."""
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = target.with_name(f".{target.name}.{os.getpid()}.tmp")
    with tmp_path.open("w", encoding="utf-8", newline="\n") as f:
        f.write(content)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp_path, target)


def load_source_keys(source_json_path: Path, skip_prefixes: list[str] | tuple[str, ...] = ("_",)) -> list[str]:
    """Load non-metadata keys from source JSON preserving exact order and case."""
    with source_json_path.open("r", encoding="utf-8") as f:
        data = json.load(f)
    prefixes = tuple(skip_prefixes)
    return [k for k in data.keys() if not (prefixes and k.startswith(prefixes))]


def load_en_keys(en_json_path: Path) -> list[str]:
    """Backward-compatible wrapper for load_source_keys."""
    return load_source_keys(en_json_path, skip_prefixes=("_",))


def sync_to_targets(
    state_path: Path,
    en_json_path: Path,
    targets: list[Path],
    export_meta_fields: dict[str, str] | None = None,
    validation_config: dict[str, Any] | None = None,
    skip_prefixes: list[str] | tuple[str, ...] = ("_",),
) -> dict[str, Any]:
    """Export review_state.json -> target JSON(s) and write atomically to all target paths."""
    with state_path.open("r", encoding="utf-8") as f:
        state = json.load(f)

    en_keys = load_source_keys(en_json_path, skip_prefixes=skip_prefixes)
    entries = state.get("entries", {})
    meta = state.get("meta", {})

    exported = build_export_dict(
        en_keys,
        entries,
        meta,
        export_meta_fields=export_meta_fields,
        validation_config=validation_config,
    )
    serialized = json.dumps(exported, ensure_ascii=False, indent=2) + "\n"

    # Round-trip parity check
    reparsed = json.loads(serialized)
    meta_key_set = set(export_meta_fields.keys()) if export_meta_fields is not None else {"_language", "_translators"}
    exported_keys = [k for k in reparsed.keys() if k not in meta_key_set]
    if exported_keys != en_keys:
        raise ValueError(f"Key parity check failed: exported {len(exported_keys)} vs source {len(en_keys)}")

    for target in targets:
        atomic_write_utf8(target, serialized)

    error_keys = []
    warning_count = 0
    exported_count = 0
    keep_en_count = 0
    for k in en_keys:
        entry = entries.get(k, {})
        if entry.get("keep_en"):
            keep_en_count += 1
            continue
        zh = entry.get("zh", "")
        if entry.get("status") != "untranslated" and zh:
            res = validate_entry(k, zh, keep_en=False, validation_config=validation_config)
            if res["errors"]:
                error_keys.append({"key": k, "errors": res["errors"]})
            else:
                exported_count += 1
            if res["warnings"]:
                warning_count += 1

    return {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "total_keys": len(en_keys),
        "exported_count": exported_count,
        "keep_en_count": keep_en_count,
        "skipped_errors": error_keys,
        "warning_count": warning_count,
        "targets": [str(t) for t in targets],
    }
