#!/usr/bin/env python3
"""Import an existing target translation JSON against source JSON and run format + glossary audits."""

from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

from init_project import _build_modules_list, classify_key, compute_ui_tags, is_keep_original, split_large_clusters
from project_config import load_project_config, resolve_path
from validator import atomic_write_utf8, load_source_keys, validate_entry

HAS_NON_ASCII_RE = re.compile(r"[^\x00-\x7f]")
HAS_LATIN_WORD_RE = re.compile(r"[A-Za-z]{2,}")


def _compile_glossary_rules(terms: list[dict[str, Any]]) -> list[dict[str, Any]]:
    compiled = []
    for t in terms:
        en = str(t.get("en", "")).strip()
        zh = str(t.get("zh", "")).strip()
        if not en or not zh:
            continue
        if t.get("status") not in ("approved", "pending_review", None, ""):
            continue
        pat = re.compile(r"(?<![A-Za-z])" + re.escape(en) + r"(?![A-Za-z])", re.IGNORECASE)
        expected = [zh] + [str(a).strip() for a in t.get("alternatives", []) if str(a).strip()]
        forbidden = [str(f).strip() for f in t.get("forbidden", []) if str(f).strip()]
        compiled.append({"en": en, "pat": pat, "expected": expected, "forbidden": forbidden})
    return compiled


def check_glossary_terms(en: str, zh: str, rules: list[dict[str, Any]]) -> list[str]:
    issues: list[str] = []
    for r in rules:
        if not r["pat"].search(en):
            continue
        if any(exp in zh for exp in r["expected"]):
            continue
        hit_forbidden = [f for f in r["forbidden"] if f in zh]
        if hit_forbidden:
            issues.append(f"{r['en']} 应译为「{r['expected'][0]}」（当前含禁用词「{'/'.join(hit_forbidden)}」）")
    return issues


def import_and_audit(
    cfg: dict[str, Any],
    target_json: Path,
    report_out: Path | None = None,
    max_chunk: int = 60,
) -> dict[str, Any]:
    source_path = resolve_path(cfg, cfg["source_json"])
    state_path = resolve_path(cfg, cfg["state_json"])
    glossary_path = resolve_path(cfg, cfg["glossary_json"])
    ref_path = resolve_path(cfg, cfg["reference_dict_json"])
    backups_dir = resolve_path(cfg, cfg["backups_dir"])
    out_report = report_out or (state_path.parent / "audit_report.json")

    if not source_path.exists():
        raise FileNotFoundError(f"Source JSON not found: {source_path}")
    if not target_json.exists():
        raise FileNotFoundError(f"Target JSON not found: {target_json}")

    skip_prefixes = cfg.get("skip_source_key_prefixes", ["_"])
    source_keys = load_source_keys(source_path, skip_prefixes=skip_prefixes)
    target_data = json.loads(target_json.read_text(encoding="utf-8"))

    ref_exact: dict[str, str] = {}
    ref_lower: dict[str, dict[str, str]] = {}
    if ref_path.exists():
        ref_raw = json.loads(ref_path.read_text(encoding="utf-8"))
        ref_exact = ref_raw.get("exact", {})
        ref_lower = ref_raw.get("lower", {})

    glossary_rules: list[dict[str, Any]] = []
    if glossary_path.exists():
        g_raw = json.loads(glossary_path.read_text(encoding="utf-8"))
        glossary_rules = _compile_glossary_rules(g_raw.get("terms", []))

    ignore_exact = set(cfg.get("audit_ignore_exact_keys", []))
    meta_keys = set(cfg.get("export_meta_fields", {}).keys()) | {"_language", "_translators"}
    source_key_set = set(source_keys)
    extra_in_target = [k for k in target_data.keys() if k not in source_key_set and k not in meta_keys]

    vc = cfg.get("validation")
    entries: dict[str, dict[str, Any]] = {}
    stats: Counter[str] = Counter()
    term_issue_counts: Counter[str] = Counter()
    term_issue_samples: dict[str, list[dict[str, str]]] = defaultdict(list)
    exact_mismatch_samples: list[dict[str, str]] = []
    regex_bugs: list[dict[str, str]] = []
    format_issues: list[dict[str, Any]] = []
    untranslated_keys: list[str] = []

    for idx, k in enumerate(source_keys):
        module_id, cluster = classify_key(k, ref_exact, ref_lower, cfg)
        tags = compute_ui_tags(k, module_id, cfg)
        raw_val = target_data.get(k, "")
        zh = raw_val if isinstance(raw_val, str) else ""
        keep_en = False
        status = "approved"
        note = ""
        source = "imported_target"

        if is_keep_original(k, cfg):
            if zh and zh != k and HAS_NON_ASCII_RE.search(zh):
                status = "question"
                tags.append("regex_bug")
                note = "【隐患】目标译文误修改了应保留原文的正则/协议标识，建议标记保留英文（导出为空串）。"
                regex_bugs.append({"key": k, "zh": zh})
                stats["regex_bug"] += 1
            else:
                keep_en = True
                zh = ""
                status = "approved"
                source = "technical_keep_en"
                note = "技术保留条目，导出为空串以保持原文。"
                stats["regex_keep_ok"] += 1
        elif not zh or (zh == k and HAS_LATIN_WORD_RE.search(k) and k not in cfg.get("date_format_defaults", {})):
            stats["missing_or_empty" if not zh else "same_as_source"] += 1
            zh = ""
            status = "untranslated"
            source = "imported_missing"
            untranslated_keys.append(k)
        else:
            notes_parts: list[str] = []
            v = validate_entry(k, zh, keep_en=False, validation_config=vc)
            if v["errors"] or v["warnings"]:
                tags.append("format_issue")
                status = "question"
                if v["errors"]:
                    notes_parts.append("【格式错误】" + "；".join(v["errors"]))
                    stats["format_error"] += 1
                if v["warnings"]:
                    notes_parts.append("【格式提示】" + "；".join(v["warnings"]))
                    stats["format_warning"] += 1
                format_issues.append({"key": k, "zh": zh, "errors": v["errors"], "warnings": v["warnings"]})

            if k in ref_exact and k not in ignore_exact and zh != ref_exact[k]:
                tags.append("term_mismatch")
                status = "question"
                notes_parts.append(f"【参考词典差异】参考译文：「{ref_exact[k]}」")
                term_issue_counts["[EXACT_REF_DIFF]"] += 1
                if len(exact_mismatch_samples) < 30:
                    exact_mismatch_samples.append({"key": k, "target": zh, "reference": ref_exact[k]})

            t_issues = check_glossary_terms(k, zh, glossary_rules)
            if t_issues:
                if "term_mismatch" not in tags:
                    tags.append("term_mismatch")
                status = "question"
                notes_parts.append("【术语差异】" + "；".join(t_issues))
                for ti in t_issues:
                    label = ti.split(" ", 1)[0]
                    term_issue_counts[label] += 1
                    if len(term_issue_samples[label]) < 5:
                        term_issue_samples[label].append({"key": k, "zh": zh, "issue": ti})

            note = " | ".join(notes_parts)
            stats["clean_approved" if status == "approved" else "flagged_question"] += 1

        entries[k] = {
            "order": idx,
            "module": module_id,
            "cluster": cluster,
            "tags": sorted(set(tags)),
            "zh": zh,
            "keep_en": keep_en,
            "status": status,
            "note": note,
            "source": source,
        }

    split_large_clusters(entries, max_chunk=max_chunk)

    imported_translators = str(target_data.get("_translators") or cfg.get("translators", "Contributor"))
    state = {
        "meta": {
            "_language": str(target_data.get("_language") or cfg.get("target_language_name", "简体中文")),
            "_translators": imported_translators,
            "project_name": str(cfg.get("project_name", "Sample App")),
            "source_locale": str(cfg.get("source_locale", "en")),
            "target_locale": str(cfg.get("target_locale", "zh-CN")),
        },
        "modules": _build_modules_list(cfg),
        "entries": entries,
    }

    if state_path.exists():
        backups_dir.mkdir(parents=True, exist_ok=True)
        ts = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        shutil.copy2(state_path, backups_dir / f"review_state-{ts}.json")
    atomic_write_utf8(state_path, json.dumps(state, ensure_ascii=False, indent=2) + "\n")

    report = {
        "total_source_keys": len(source_keys),
        "extra_keys_in_target": len(extra_in_target),
        "extra_keys_sample": extra_in_target[:15],
        "stats": dict(stats),
        "untranslated_count": len(untranslated_keys),
        "untranslated_sample": untranslated_keys[:20],
        "regex_bugs": regex_bugs,
        "format_error_count": sum(1 for fi in format_issues if fi["errors"]),
        "format_error_samples": [fi for fi in format_issues if fi["errors"]][:20],
        "format_warning_count": sum(1 for fi in format_issues if fi["warnings"] and not fi["errors"]),
        "term_issue_counts": dict(term_issue_counts.most_common()),
        "exact_mismatch_samples": exact_mismatch_samples,
        "term_issue_samples": dict(term_issue_samples),
    }
    atomic_write_utf8(out_report, json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description="Import an existing target translation JSON and audit format/terminology")
    parser.add_argument("--config", help="Path to config JSON")
    parser.add_argument("--target-json", required=True, help="Existing translated JSON file to import and audit")
    parser.add_argument("--report-out", help="Output path for audit report JSON")
    parser.add_argument("--max-chunk", type=int, default=60)
    args = parser.parse_args()

    cfg = load_project_config(args.config)
    report = import_and_audit(
        cfg,
        target_json=Path(args.target_json),
        report_out=Path(args.report_out) if args.report_out else None,
        max_chunk=args.max_chunk,
    )
    print(f"Audited {report['total_source_keys']} keys (extra in target: {report['extra_keys_in_target']})")
    print("Stats:", json.dumps(report["stats"], ensure_ascii=False))
    print(f"Regex bugs: {len(report['regex_bugs'])}, Format errors: {report['format_error_count']}, Untranslated: {report['untranslated_count']}")
    if report["term_issue_counts"]:
        print("Term issues:", json.dumps(report["term_issue_counts"], ensure_ascii=False))


if __name__ == "__main__":
    main()
