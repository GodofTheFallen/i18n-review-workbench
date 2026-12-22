#!/usr/bin/env python3
"""Export filtered entries into evenly sized JSON batch files with glossary hints for AI translation/review."""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

from project_config import load_project_config, resolve_path
from validator import atomic_write_utf8


def _compile_glossary(terms: list[dict[str, Any]]) -> list[tuple[re.Pattern[str], dict[str, Any]]]:
    pairs: list[tuple[re.Pattern[str], dict[str, Any]]] = []
    for t in sorted(terms, key=lambda x: len(x.get("en", "")), reverse=True):
        en = str(t.get("en", "")).strip()
        if not en:
            continue
        pat = re.compile(r"(?<![A-Za-z])" + re.escape(en) + r"(?![A-Za-z])", re.IGNORECASE)
        pairs.append((pat, t))
    return pairs


def _match_terms(text: str, matcher: list[tuple[re.Pattern[str], dict[str, Any]]]) -> list[dict[str, Any]]:
    hits: list[dict[str, Any]] = []
    seen: set[str] = set()
    for pat, t in matcher:
        en = t["en"]
        if en in seen:
            continue
        if pat.search(text):
            seen.add(en)
            item: dict[str, Any] = {"en": en, "zh": t.get("zh", ""), "kind": t.get("kind", "")}
            if t.get("forbidden"):
                item["forbidden"] = t["forbidden"]
            hits.append(item)
        if len(hits) >= 12:
            break
    return hits


def export_batches(
    cfg: dict[str, Any],
    modules: list[str] | None = None,
    status: str = "untranslated",
    tag: str | None = None,
    chunk_size: int = 120,
    prefix: str = "batch",
    out_dir: Path | None = None,
) -> list[dict[str, Any]]:
    state_path = resolve_path(cfg, cfg["state_json"])
    glossary_path = resolve_path(cfg, cfg["glossary_json"])
    batches_dir = out_dir or resolve_path(cfg, cfg["batches_dir"])

    state = json.loads(state_path.read_text(encoding="utf-8"))
    terms = []
    if glossary_path.exists():
        terms = json.loads(glossary_path.read_text(encoding="utf-8")).get("terms", [])
    matcher = _compile_glossary(terms)

    mod_set = set(modules) if modules else None
    items: list[dict[str, Any]] = []
    for k, e in state.get("entries", {}).items():
        if mod_set and e.get("module") not in mod_set:
            continue
        if status and status != "all" and e.get("status") != status:
            continue
        tags = e.get("tags", [])
        if tag and tag not in tags:
            continue
        if e.get("keep_en"):
            continue
        items.append({
            "key": k,
            "current_zh": e.get("zh", ""),
            "module": e.get("module", ""),
            "cluster": e.get("cluster", ""),
            "tags": tags,
            "note": e.get("note", ""),
            "matched_terms": _match_terms(k, matcher),
        })

    items.sort(key=lambda x: (x["module"], x["cluster"], x["key"]))
    if not items:
        return []

    chunk_size = max(1, int(chunk_size))
    batches_dir.mkdir(parents=True, exist_ok=True)
    written: list[dict[str, Any]] = []
    total = len(items)
    num_parts = (total + chunk_size - 1) // chunk_size
    base = total // num_parts
    rem = total % num_parts
    pos = 0
    for i in range(num_parts):
        sz = base + (1 if i < rem else 0)
        chunk = items[pos: pos + sz]
        pos += sz
        out_file = batches_dir / f"in_{prefix}_{i + 1}.json"
        atomic_write_utf8(out_file, json.dumps(chunk, ensure_ascii=False, indent=2) + "\n")
        written.append({"file": str(out_file), "count": len(chunk)})
    return written


def main() -> None:
    parser = argparse.ArgumentParser(description="Export filtered entries into JSON batches for AI translation or review")
    parser.add_argument("--config", help="Path to config JSON")
    parser.add_argument("--modules", nargs="*", help="Filter by module IDs (e.g. M03 M04)")
    parser.add_argument("--status", default="untranslated", help="Status filter: untranslated, pending_review, question, approved, or all")
    parser.add_argument("--tag", help="Optional tag filter (e.g. term_mismatch, format_issue)")
    parser.add_argument("--chunk-size", type=int, default=120, help="Target entries per batch file")
    parser.add_argument("--prefix", default="batch", help="Filename prefix -> in_<prefix>_N.json")
    parser.add_argument("--out-dir", help="Override output directory (defaults to config.batches_dir)")
    args = parser.parse_args()

    cfg = load_project_config(args.config)
    written = export_batches(
        cfg,
        modules=args.modules or None,
        status=args.status,
        tag=args.tag,
        chunk_size=args.chunk_size,
        prefix=args.prefix,
        out_dir=Path(args.out_dir) if args.out_dir else None,
    )
    if not written:
        print("No matching entries found.")
        return
    total = sum(w["count"] for w in written)
    print(f"Exported {total} entries into {len(written)} batch file(s):")
    for w in written:
        print(f"  {w['file']} ({w['count']} entries)")


if __name__ == "__main__":
    main()
