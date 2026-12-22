#!/usr/bin/env python3
"""Generic reference dictionary extractor (.po, flat .json, or Godot 4 .pck / PE32+ .exe)."""

from __future__ import annotations

import argparse
import json
import re
import struct
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

from project_config import load_project_config, resolve_path
from validator import atomic_write_utf8


def _po_unescape(text: str) -> str:
    """Unescape standard gettext .po string literal escapes."""
    out: list[str] = []
    i = 0
    n = len(text)
    escapes = {"n": "\n", "r": "\r", "t": "\t", '"': '"', "\\": "\\"}
    while i < n:
        ch = text[i]
        if ch == "\\" and i + 1 < n:
            nxt = text[i + 1]
            out.append(escapes.get(nxt, nxt))
            i += 2
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def parse_po(po_text: str) -> dict[str, str]:
    """Parse a gettext .po file supporting multiline strings and escapes."""
    result: dict[str, str] = {}
    msgid_parts: list[str] | None = None
    msgstr_parts: list[str] | None = None
    mode: str | None = None
    skip_entry = False

    def flush() -> None:
        nonlocal msgid_parts, msgstr_parts, mode, skip_entry
        if not skip_entry and msgid_parts is not None and msgstr_parts is not None:
            msgid = "".join(msgid_parts)
            msgstr = "".join(msgstr_parts)
            if msgid and msgstr:
                result[msgid] = msgstr
        msgid_parts = None
        msgstr_parts = None
        mode = None
        skip_entry = False

    str_re = re.compile(r'^"(.*)"$')
    for raw_line in po_text.splitlines():
        line = raw_line.strip()
        if not line:
            flush()
            continue
        if line.startswith("#"):
            if line.startswith("#,") and "fuzzy" in line:
                skip_entry = True
            continue
        if line.startswith("msgctxt "):
            skip_entry = True
            continue
        if line.startswith("msgid "):
            if msgid_parts is not None and msgstr_parts is not None:
                flush()
            m = str_re.match(line[6:].strip())
            msgid_parts = [_po_unescape(m.group(1))] if m else []
            mode = "id"
            continue
        if line.startswith("msgstr "):
            m = str_re.match(line[7:].strip())
            msgstr_parts = [_po_unescape(m.group(1))] if m else []
            mode = "str"
            continue
        if line.startswith("msgstr["):
            mode = "skip"
            continue
        m = str_re.match(line)
        if m:
            if mode == "id" and msgid_parts is not None:
                msgid_parts.append(_po_unescape(m.group(1)))
            elif mode == "str" and msgstr_parts is not None:
                msgstr_parts.append(_po_unescape(m.group(1)))

    flush()
    return result


def read_godot_pck_file(path: Path, target_name: str) -> bytes:
    """Read a single file from a standalone Godot 4 .pck or one embedded in a PE32+ .exe."""
    with path.open("rb") as f:
        head_magic = f.read(4)
        if head_magic == b"GDPC":
            pck_start = 0
        else:
            f.seek(0x3C)
            pe_offset = struct.unpack("<I", f.read(4))[0]
            # PE32+ security directory sits at pe_offset + 24 + 144
            f.seek(pe_offset + 24 + 144)
            cert_off = struct.unpack("<I", f.read(4))[0]
            if cert_off > 0:
                end = cert_off
            else:
                f.seek(0, 2)
                end = f.tell()

            f.seek(end - 12)
            pck_size, trailer_magic = struct.unpack("<QI", f.read(12))
            if trailer_magic != 0x43504447:  # 'GDPC'
                raise ValueError(f"Unexpected PCK trailer magic: 0x{trailer_magic:08X}")
            pck_start = end - 12 - pck_size

        f.seek(pck_start)
        magic2, _pck_ver, _maj, _minor, _patch, _flags, file_base, dir_off = struct.unpack("<6I2Q", f.read(40))
        if magic2 != 0x43504447:
            raise ValueError(f"Unexpected PCK header magic: 0x{magic2:08X}")

        f.seek(pck_start + dir_off)
        count = struct.unpack("<I", f.read(4))[0]
        normalized_target = target_name.lstrip("/")
        for _ in range(count):
            nlen = struct.unpack("<I", f.read(4))[0]
            name = f.read(nlen).rstrip(b"\x00").decode("utf-8", errors="replace").lstrip("/")
            off, fsize = struct.unpack("<2Q", f.read(16))
            f.read(20)  # 16-byte md5 + 4-byte flags
            if name == normalized_target:
                f.seek(pck_start + file_base + off)
                return f.read(fsize)

    raise FileNotFoundError(f"{target_name!r} not found inside {path}")


def build_reference_dict(exact: dict[str, str], source_label: str) -> dict[str, Any]:
    """Build normalized reference_dict.json payload with exact + lowercase lookup maps."""
    lower: dict[str, dict[str, str]] = {}
    for k, v in exact.items():
        lk = k.lower()
        if lk not in lower:
            lower[lk] = {"msgid": k, "msgstr": v}
    return {
        "source": source_label,
        "exact_count": len(exact),
        "exact": exact,
        "lower": lower,
    }


def extract_from_source(
    po_path: Path | None = None,
    json_path: Path | None = None,
    godot_exe: Path | None = None,
    pck_entry: str = "Locale/zh_CN.po",
) -> dict[str, Any]:
    if po_path is not None:
        exact = parse_po(po_path.read_text(encoding="utf-8"))
        return build_reference_dict(exact, str(po_path))
    if json_path is not None:
        raw = json.loads(json_path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise ValueError(f"Expected JSON object in {json_path}")
        exact = {str(k): str(v) for k, v in raw.items() if isinstance(v, str) and v and not str(k).startswith("_")}
        return build_reference_dict(exact, str(json_path))
    if godot_exe is not None:
        raw_bytes = read_godot_pck_file(godot_exe, pck_entry)
        exact = parse_po(raw_bytes.decode("utf-8"))
        return build_reference_dict(exact, f"{godot_exe}::{pck_entry}")
    raise ValueError("Specify one of --po, --json, or --godot-exe")


def main() -> None:
    parser = argparse.ArgumentParser(description="Extract a normalized reference_dict.json for exact-match prefill and auditing")
    parser.add_argument("--config", help="Path to config JSON")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--po", help="Path to a gettext .po file")
    group.add_argument("--json", help="Path to a flat {source: target} JSON dictionary")
    group.add_argument("--godot-exe", help="Path to a Godot 4 .pck or PE32+ .exe with embedded PCK")
    parser.add_argument("--pck-entry", default="Locale/zh_CN.po", help="Internal PCK entry path (with --godot-exe)")
    parser.add_argument("--out", help="Output path (defaults to config.reference_dict_json)")
    args = parser.parse_args()

    cfg = load_project_config(args.config)
    out_path = Path(args.out) if args.out else resolve_path(cfg, cfg["reference_dict_json"])

    payload = extract_from_source(
        po_path=Path(args.po) if args.po else None,
        json_path=Path(args.json) if args.json else None,
        godot_exe=Path(args.godot_exe) if args.godot_exe else None,
        pck_entry=args.pck_entry,
    )
    atomic_write_utf8(out_path, json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
    print(f"Saved {out_path} ({payload['exact_count']} exact entries from {payload['source']})")


if __name__ == "__main__":
    main()
