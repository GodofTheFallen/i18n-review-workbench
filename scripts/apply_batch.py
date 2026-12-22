#!/usr/bin/env python3
"""Merge translated or patched batch JSON files into review_state.json, validate, backup, and sync."""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

from project_config import load_project_config, resolve_path
from validator import atomic_write_utf8, sync_to_targets, validate_entry


def apply_batches(
    cfg: dict[str, Any],
    files: list[str | Path],
    modules: list[str] | None = None,
    target_status: str = "pending_review",
    allow_overwrite: bool = False,
    clear_tags: list[str] | None = None,
    source_label: str = "ai_batch",
    no_sync: bool = False,
) -> dict[str, Any]:
    state_path = resolve_path(cfg, cfg["state_json"])
    backups_dir = resolve_path(cfg, cfg["backups_dir"])
    batches_dir = resolve_path(cfg, cfg["batches_dir"])
    source_json = resolve_path(cfg, cfg["source_json"])
    vc = cfg.get("validation")
    skip_prefixes = cfg.get("skip_source_key_prefixes", ["_"])

    merged: dict[str, str] = {}
    for raw in files:
        p = Path(raw)
        if not p.is_absolute() and not p.exists():
            p = batches_dir / raw
        if not p.exists():
            raise FileNotFoundError(f"Missing batch output: {p}")
        data = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError(f"Batch output must be a JSON object mapping {{source_key: translation}}: {p}")
        for k, v in data.items():
            if not isinstance(v, str):
                raise ValueError(f"Non-string translation for {k!r} in {p}")
            if k in merged and merged[k] != v:
                raise ValueError(f"Conflicting duplicate translation for key {k!r} in {p}")
            merged[k] = v

    state = json.loads(state_path.read_text(encoding="utf-8"))
    entries = state["entries"]
    target_mods = set(modules) if modules else None
    tags_to_clear = set(clear_tags or [])

    applied = 0
    skipped_reviewed = 0
    missing_keys: list[str] = []
    errors: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    applied_by_mod: Counter[str] = Counter()

    for k, val in merged.items():
        if k not in entries:
            missing_keys.append(k)
            continue
        e = entries[k]
        if target_mods and e.get("module") not in target_mods:
            continue
        if not allow_overwrite and e.get("status") != "untranslated":
            skipped_reviewed += 1
            continue
        if not val:
            continue
        check = validate_entry(k, val, keep_en=False, validation_config=vc)
        if check["errors"]:
            errors.append({"module": e.get("module", ""), "key": k, "zh": val, "errors": check["errors"]})
            continue
        if check["warnings"]:
            warnings.append({"module": e.get("module", ""), "key": k, "zh": val, "warnings": check["warnings"]})
        e["zh"] = val
        e["keep_en"] = False
        e["status"] = target_status
        e["source"] = source_label
        if tags_to_clear:
            e["tags"] = [t for t in e.get("tags", []) if t not in tags_to_clear]
        applied += 1
        applied_by_mod[e.get("module", "")] += 1

    if errors:
        raise ValueError(f"Validation failed for {len(errors)} entries: {errors[:5]}")

    backup_path = ""
    if applied:
        backups_dir.mkdir(parents=True, exist_ok=True)
        ts = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        bp = backups_dir / f"review_state-{ts}.json"
        shutil.copy2(state_path, bp)
        backup_path = str(bp)
        atomic_write_utf8(state_path, json.dumps(state, ensure_ascii=False, indent=2) + "\n")

    sync_report = None
    if not no_sync:
        targets = [resolve_path(cfg, t) for t in cfg.get("sync_targets", [])]
        if targets:
            sync_report = sync_to_targets(
                state_path,
                source_json,
                targets,
                export_meta_fields=cfg.get("export_meta_fields"),
                validation_config=vc,
                skip_prefixes=skip_prefixes,
            )

    return {
        "applied": applied,
        "applied_by_module": dict(sorted(applied_by_mod.items())),
        "skipped_reviewed": skipped_reviewed,
        "unknown_keys": missing_keys,
        "warnings": warnings,
        "backup_path": backup_path,
        "sync_report": sync_report,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Apply translated/patched batch JSON outputs to review_state.json")
    parser.add_argument("--config", help="Path to config JSON")
    parser.add_argument("--files", nargs="+", required=True, help="Batch JSON filenames (resolved in cwd or config.batches_dir)")
    parser.add_argument("--modules", nargs="*", help="Optional module filter (e.g. M03 M04)")
    parser.add_argument("--target-status", default="pending_review", choices=["pending_review", "approved", "question"])
    parser.add_argument("--allow-overwrite", action="store_true", help="Allow updating entries whose status is not untranslated")
    parser.add_argument("--clear-tags", nargs="*", help="Tags to remove from updated entries (e.g. term_mismatch format_issue)")
    parser.add_argument("--source", default="ai_batch", help="Source label stored on applied entries")
    parser.add_argument("--no-sync", action="store_true", help="Skip syncing target JSON files")
    args = parser.parse_args()

    cfg = load_project_config(args.config)
    try:
        res = apply_batches(
            cfg,
            files=args.files,
            modules=args.modules or None,
            target_status=args.target_status,
            allow_overwrite=args.allow_overwrite,
            clear_tags=args.clear_tags,
            source_label=args.source,
            no_sync=args.no_sync,
        )
    except Exception as exc:
        print(f"ABORTING: {exc}", file=sys.stderr)
        sys.exit(1)

    print(f"Applied: {res['applied']} {res['applied_by_module']}")
    print(f"Skipped already-reviewed: {res['skipped_reviewed']}")
    print(f"Unknown keys: {len(res['unknown_keys'])}")
    print(f"Warnings: {len(res['warnings'])}")
    for w in res["warnings"][:20]:
        print(f"  WARN [{w['module']}] {w['key']!r}: {w['warnings']}")
    if res["backup_path"]:
        print(f"Backup: {res['backup_path']}")
    if res["sync_report"]:
        print("Synced:", json.dumps(res["sync_report"], ensure_ascii=False))


if __name__ == "__main__":
    main()
