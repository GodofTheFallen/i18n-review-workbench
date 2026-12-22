#!/usr/bin/env python3
"""Initialize review_state.json and glossary.json from a source JSON file using config rules."""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

from project_config import load_project_config, resolve_path
from validator import PLACEHOLDER_RE, atomic_write_utf8, load_source_keys, sync_to_targets, validate_entry

DEFAULT_MODULES = [
    ("M01", "技术保留与格式串"),
    ("M02", "参考词典精确匹配"),
    ("M03", "界面按钮与短标签"),
    ("M04", "拼接片段与占位符模板"),
    ("M05", "多行悬浮提示与说明"),
    ("M06", "常规长文本"),
]


def is_keep_original(key: str, cfg: dict[str, Any]) -> bool:
    if key in set(cfg.get("keep_original_exact", [])):
        return True
    for pat in cfg.get("keep_original_patterns", []):
        if re.search(pat, key):
            return True
    return False


def compute_ui_tags(key: str, module_id: str, cfg: dict[str, Any]) -> list[str]:
    tags: list[str] = []
    vc = cfg.get("validation", {})
    ph_re = re.compile(vc.get("placeholder_regex", r"\{\d+\}"))
    named_re = re.compile(vc.get("named_placeholder_regex", r"\{[A-Za-z_][A-Za-z0-9_]*\}"))
    attached_re = re.compile(vc.get("attached_suffix_regex", r"[A-Za-z](\{\d+\})"))
    symbols = vc.get("layout_symbols", ["·", "›", "✓", "▶", "×", "→", "★"])

    if is_keep_original(key, cfg):
        tags.append("regex_keep")
    if key in cfg.get("date_format_defaults", {}):
        tags.append("date_format")
    if attached_re.search(key):
        tags.append("plural_placeholder")
    if module_id == "M02":
        tags.append("official_exact")
    if "\n" in key:
        tags.append("tooltip_multiline")
    if key and (key[0] in " ·,;:.(" or (len(key) > 1 and key[-1] in " ·,:(")):
        tags.append("fragment")
    if ph_re.search(key) or named_re.search(key):
        tags.append("has_placeholders")
    if any(sym in key for sym in symbols):
        tags.append("has_symbols")
    if (
        "\n" not in key
        and "{" not in key
        and len(key) <= 28
        and key
        and key[0].isupper()
        and not key.endswith(".")
        and not is_keep_original(key, cfg)
        and key not in cfg.get("date_format_defaults", {})
    ):
        tags.append("button_or_tab")
    return sorted(set(tags))


def _match_custom_module(key: str, custom_modules: list[dict[str, Any]]) -> tuple[str, str] | None:
    lk = key.lower()
    for mod in custom_modules:
        mid = str(mod.get("id", "")).strip()
        title = str(mod.get("title", mid))
        if not mid:
            continue
        for cl in mod.get("clusters", []):
            kws = [str(w).lower() for w in cl.get("keywords", []) if w]
            if kws and any(w in lk for w in kws):
                return mid, str(cl.get("title", title))
        kws = [str(w).lower() for w in mod.get("keywords", []) if w]
        if kws and any(w in lk for w in kws):
            return mid, title
    return None


def classify_key(
    key: str,
    ref_exact: dict[str, str],
    ref_lower: dict[str, dict[str, str]],
    cfg: dict[str, Any],
) -> tuple[str, str]:
    if is_keep_original(key, cfg):
        return "M01", "1A · 技术保留（正则 / 协议 / 标识）"
    if key in cfg.get("date_format_defaults", {}):
        return "M01", "1B · 日期时间格式串"

    if key in ref_exact or key.lower() in ref_lower:
        return "M02", "2A · 参考词典精确/大小写匹配"

    custom_modules = cfg.get("modules") or []
    hit = _match_custom_module(key, custom_modules)
    if hit is not None:
        return hit

    if "\n" in key:
        return "M05", "5A · 多行悬浮提示与说明"
    if key and (key[0] in " ·,;:.(" or (len(key) > 1 and key[-1] in " ·,:(" and not key.endswith("..."))):
        return "M04", "4A · 首尾拼接片段"
    vc = cfg.get("validation", {})
    ph_re = re.compile(vc.get("placeholder_regex", r"\{\d+\}"))
    named_re = re.compile(vc.get("named_placeholder_regex", r"\{[A-Za-z_][A-Za-z0-9_]*\}"))
    if ph_re.search(key) or named_re.search(key) or PLACEHOLDER_RE.search(key):
        return "M04", "4B · 占位符与动态模板"
    if len(key) <= 32 and not key.endswith("."):
        return "M03", "3A · 界面按钮与短标签"
    return "M06", "6A · 常规长文本"


def split_large_clusters(entries: dict[str, dict[str, Any]], max_chunk: int = 60) -> None:
    """Split oversized clusters evenly into alphabetical sub-clusters for comfortable review."""
    by_cluster: dict[str, list[str]] = defaultdict(list)
    for k, e in entries.items():
        by_cluster[e["cluster"]].append(k)

    for cluster, keys in list(by_cluster.items()):
        if len(keys) <= max_chunk:
            continue
        sorted_keys = sorted(keys, key=lambda s: (s.lower(), s))
        n = len(sorted_keys)
        parts = (n + max_chunk - 1) // max_chunk
        base_size = n // parts
        rem = n % parts
        pos = 0
        for i in range(parts):
            sz = base_size + (1 if i < rem else 0)
            chunk = sorted_keys[pos: pos + sz]
            pos += sz
            first_ch = re.sub(r"[^A-Za-z0-9]", "", chunk[0])[:1].upper() or "#"
            last_ch = re.sub(r"[^A-Za-z0-9]", "", chunk[-1])[:1].upper() or "#"
            label = f"{cluster} ({i + 1:02d}/{parts:02d} · {first_ch}–{last_ch})"
            for k in chunk:
                entries[k]["cluster"] = label


def _build_modules_list(cfg: dict[str, Any]) -> list[dict[str, str]]:
    seen: set[str] = set()
    mods: list[dict[str, str]] = []
    for mid, title in DEFAULT_MODULES:
        mods.append({"id": mid, "title": title})
        seen.add(mid)
    for m in cfg.get("modules") or []:
        mid = str(m.get("id", "")).strip()
        if mid and mid not in seen:
            mods.append({"id": mid, "title": str(m.get("title", mid))})
            seen.add(mid)
    return mods


def init_project(
    cfg: dict[str, Any],
    source_json_override: Path | None = None,
    glossary_template: Path | None = None,
    force: bool = False,
    no_sync: bool = False,
    max_chunk: int = 60,
) -> dict[str, Any]:
    source_path = source_json_override or resolve_path(cfg, cfg["source_json"])
    state_path = resolve_path(cfg, cfg["state_json"])
    glossary_path = resolve_path(cfg, cfg["glossary_json"])
    ref_path = resolve_path(cfg, cfg["reference_dict_json"])

    if not source_path.exists():
        raise FileNotFoundError(f"Source JSON not found: {source_path}")

    ref_exact: dict[str, str] = {}
    ref_lower: dict[str, dict[str, str]] = {}
    if ref_path.exists():
        ref_data = json.loads(ref_path.read_text(encoding="utf-8"))
        ref_exact = ref_data.get("exact", {})
        ref_lower = ref_data.get("lower", {})

    skip_prefixes = cfg.get("skip_source_key_prefixes", ["_"])
    source_keys = load_source_keys(source_path, skip_prefixes=skip_prefixes)

    # Initialize glossary.json if missing or --force
    if force or not glossary_path.exists():
        if glossary_template is not None and glossary_template.exists():
            g_payload = json.loads(glossary_template.read_text(encoding="utf-8"))
        else:
            g_payload = {"terms": []}
        atomic_write_utf8(glossary_path, json.dumps(g_payload, ensure_ascii=False, indent=2) + "\n")

    entries: dict[str, dict[str, Any]] = {}
    mod_counts: Counter[str] = Counter()
    vc = cfg.get("validation")
    date_defaults = cfg.get("date_format_defaults", {})

    for idx, key in enumerate(source_keys):
        module_id, cluster = classify_key(key, ref_exact, ref_lower, cfg)
        tags = compute_ui_tags(key, module_id, cfg)
        zh = ""
        keep_en = False
        status = "untranslated"
        note = ""
        source = ""

        if module_id == "M01":
            if is_keep_original(key, cfg):
                keep_en = True
                status = "pending_review"
                source = "technical_keep_en"
                note = "技术保留条目（正则/协议/标识），导出为空串以保持原文，切勿翻译。"
            elif key in date_defaults:
                zh = str(date_defaults[key])
                status = "pending_review"
                source = "date_format_default"
                note = "日期时间格式串，请确认目标语言显示样式。"
        elif module_id == "M02":
            if key in ref_exact:
                zh = ref_exact[key]
                source = f"reference_exact:{key}"
                note = "与参考词典精确一致"
            else:
                hit = ref_lower[key.lower()]
                zh = hit["msgstr"]
                source = f"reference_lower:{hit['msgid']}"
                note = f"参考词典大小写不敏感匹配：'{hit['msgid']}' => '{hit['msgstr']}'"
            check = validate_entry(key, zh, keep_en=False, validation_config=vc)
            if check["errors"]:
                note = f"参考词典存在格式差异需人工确认：{'; '.join(check['errors'])}"
            status = "pending_review"

        entries[key] = {
            "order": idx,
            "module": module_id,
            "cluster": cluster,
            "tags": tags,
            "zh": zh,
            "keep_en": keep_en,
            "status": status,
            "note": note,
            "source": source,
        }
        mod_counts[module_id] += 1

    split_large_clusters(entries, max_chunk=max_chunk)

    state = {
        "meta": {
            "_language": str(cfg.get("target_language_name", "简体中文")),
            "_translators": str(cfg.get("translators", "Contributor")),
            "project_name": str(cfg.get("project_name", "Sample App")),
            "source_locale": str(cfg.get("source_locale", "en")),
            "target_locale": str(cfg.get("target_locale", "zh-CN")),
        },
        "modules": _build_modules_list(cfg),
        "entries": entries,
    }
    atomic_write_utf8(state_path, json.dumps(state, ensure_ascii=False, indent=2) + "\n")

    sync_report = None
    if not no_sync:
        targets = [resolve_path(cfg, t) for t in cfg.get("sync_targets", [])]
        if targets:
            sync_report = sync_to_targets(
                state_path,
                source_path,
                targets,
                export_meta_fields=cfg.get("export_meta_fields"),
                validation_config=vc,
                skip_prefixes=skip_prefixes,
            )

    return {
        "state_path": str(state_path),
        "glossary_path": str(glossary_path),
        "total_keys": len(source_keys),
        "module_counts": dict(sorted(mod_counts.items())),
        "sync_report": sync_report,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Initialize review_state.json and glossary.json from source JSON")
    parser.add_argument("--config", help="Path to config JSON")
    parser.add_argument("--source-json", help="Override source JSON path")
    parser.add_argument("--glossary-template", help="Optional initial glossary JSON file (e.g. examples/sample_glossary.json)")
    parser.add_argument("--force", action="store_true", help="Overwrite existing glossary.json")
    parser.add_argument("--no-sync", action="store_true", help="Skip initial sync to target JSON paths")
    parser.add_argument("--max-chunk", type=int, default=60, help="Split clusters larger than this many entries")
    args = parser.parse_args()

    cfg = load_project_config(args.config)
    res = init_project(
        cfg,
        source_json_override=Path(args.source_json) if args.source_json else None,
        glossary_template=Path(args.glossary_template) if args.glossary_template else None,
        force=args.force,
        no_sync=args.no_sync,
        max_chunk=args.max_chunk,
    )
    print(f"Initialized {res['state_path']} ({res['total_keys']} entries)")
    print(f"Glossary: {res['glossary_path']}")
    print("Modules:", json.dumps(res["module_counts"], ensure_ascii=False))
    if res["sync_report"]:
        print("Initial sync:", json.dumps(res["sync_report"], ensure_ascii=False))


if __name__ == "__main__":
    main()
