# i18n-review-workbench

**English | [简体中文](./README.zh-CN.md)**

A **zero-dependency**, **AI-collaborative** localization and interactive web review workbench for games, mods, and apps using key-value JSON translation files.

Built purely with **Python 3 standard library** + **vanilla HTML/CSS/JS** — no `pip install`, no `npm install`, no build step.

> **Looking for AI Agent instructions or secondary development guidance?** Read [AGENTS.md](./AGENTS.md).

---

## Features

- **Project-agnostic & config-driven**: Point `config.json` at any JSON localization project (`source_json`, `sync_targets`, custom modules, glossary kinds, validation regexes, optional metadata headers).
- **Zero-plaintext security**: Built-in salted `PBKDF2-HMAC-SHA256` + single-use nonce **SCRAM challenge-response** authentication (`data/auth.json` never stores plaintext passwords, works over plain HTTP origins without `crypto.subtle`), plus CSRF custom header (`X-I18N-WB: 1`) and per-IP rate limiting (5 failures / 10 min → HTTP 429).
- **Dual-stack IPv4 + IPv6 server**: Ready for localhost (`127.0.0.1`), LAN, or remote/mobile review (`--host ::`).
- **Mobile-first interactive UI**: Native swipeable `<dialog>` drawer, container-query stacked glossary cards, `100dvh` / safe-area layout, `44px` touch targets, IME-safe `Ctrl+Enter` approve-and-advance shortcut, dark/light system theme, and HTTP clipboard fallback.
- **Strict format & terminology validation**:
  - Positional placeholders (`{0}`, `{1}`) with optional word-attached English suffix omission (e.g. `item{1}`).
  - Named formula/template placeholders (`{BaseRate}`).
  - Exact `\n` count parity, layout symbol warnings (`·`, `›`, `✓`, `▶`, `×`, `→`, `★`), and leading/trailing whitespace checks for concatenation fragments.
  - Glossary & reference dictionary mismatch detection (`forbidden` term checks + exact reference diffs).
- **Atomic key-order-preserving sync**: Exports clean UTF-8 (no BOM) JSON preserving exact source key order and case sensitivity (e.g., `"10 min"` vs `"10 Min"`), safely falling back to empty string `""` for invalid/untranslated/`keep_en` entries.
- **AI-friendly CLI pipeline**: Reference extraction (`.po`, flat `.json`, Godot 4 `.pck` / embedded PE32+ `.exe`), project initialization with automatic cluster splitting, glossary-annotated batch export, validated batch merging, and upstream translation auditing.

---

## Quick Start (30-Second Demo)

The repository ships with synthetic demo strings under `examples/` (no real game data included):

```bash
# 1. Initialize demo review state and glossary using config.example.json
python scripts/init_project.py --glossary-template examples/sample_glossary.json

# 2. Start the workbench locally and open in your browser
python server.py --host 127.0.0.1 --port 18765 --open
```

On first launch, a random password is generated and printed **once** in the terminal (only its salted PBKDF2-SHA256 SCRAM verifier is written to `data/auth.json`).

To set your own password interactively (hidden input, minimum 8 chars):

```bash
python server.py --set-password
```

---

## Using With Your Own Project

1. Copy `config.example.json` to `config.json` (gitignored):
   ```bash
   cp config.example.json config.json
   ```
2. Edit `config.json`:
   - `source_json`: Path to your source locale JSON (e.g., `en.json`).
   - `sync_targets`: List of output paths written atomically on every sync (e.g., repository lang file + live app/mod folder).
   - `export_meta_fields`: Top-level metadata keys written at the top of exported JSON (e.g. `{"_language": "简体中文", "_translators": "YourName"}`). Set to `{}` to disable metadata keys completely.
   - `validation`: Customize placeholder regexes, named placeholder regex, optional suffix omission, layout symbols, and leading/trailing space checks.
   - `keep_original_patterns` / `keep_original_exact`: Regexes/literals that must remain untranslated (exported as `""`).
   - `glossary_kinds`: Categories shown in the Glossary view and filter dropdown.
   - `modules`: Optional keyword-based module/cluster definitions (falls back to a smart 6-module generic classifier when omitted/empty).
3. *(Optional)* Extract a reference dictionary from an existing `.po`, flat `.json`, or Godot 4 `.pck` / `.exe`:
   ```bash
   python scripts/extract_reference.py --po path/to/zh_CN.po
   # or:
   python scripts/extract_reference.py --json path/to/ref_dict.json
   # or:
   python scripts/extract_reference.py --godot-exe path/to/Game.exe --pck-entry Locale/zh_CN.po
   ```
4. Initialize or import existing translations:
   ```bash
   # New project from scratch:
   python scripts/init_project.py --config config.json

   # OR import & audit an existing community/upstream translation:
   python scripts/import_and_audit.py --config config.json --target-json path/to/existing_zh-CN.json
   ```
5. Start the server (double-click `start-workbench.bat` / `启动审阅工作台.bat` on Windows, or run):
   ```bash
   python server.py --host :: --port 18765 --open
   ```

---

## CLI Tools Overview

| Script | Purpose |
| --- | --- |
| `server.py` | Dual-stack HTTP workbench server (`--config`, `--host`, `--port`, `--open`, `--set-password`) |
| `scripts/project_config.py` | Unified configuration loader (`--config` → `I18N_WB_CONFIG` → `config.json` → `config.example.json` → defaults) |
| `scripts/validator.py` | Entry validation and atomic key-order-preserving multi-target JSON exporter |
| `scripts/extract_reference.py` | Extract `reference_dict.json` from `.po`, flat `.json`, or Godot 4 `.pck` / PE32+ `.exe` |
| `scripts/init_project.py` | Initialize `review_state.json` + `glossary.json` with automatic cluster splitting |
| `scripts/export_batch.py` | Export filtered entries into evenly sized `in_<prefix>_N.json` chunks with glossary hints |
| `scripts/apply_batch.py` | Merge `out_*.json` translation/patch batches with validation, automatic backup, and sync |
| `scripts/import_and_audit.py` | Import an existing translation JSON and audit regex leaks, format errors, reference diffs, and glossary conflicts |

---

## Remote / Mobile Access Notes

- Run with `--host :: --port 18765` to accept both IPv4 and IPv6 connections.
- The built-in SCRAM login prevents plaintext password transmission even over plain HTTP, and blocks brute force via per-IP rate limiting. For public internet exposure, placing a TLS reverse proxy (Caddy / Nginx / Cloudflare Tunnel) in front of `--host 127.0.0.1` is still recommended.
- `data/` and `config.json` are gitignored so your credentials, extracted reference texts, translation drafts, and backups are never committed.

---

## Tests

```bash
python -m unittest discover -s tests -v
```

---

## Attribution & License

- **Author**: **GodofTheFallen**
- **Built with**: **Google Antigravity**
- **License**: [MIT + NO CLAUDE License (MITNC-1.0)](./LICENSE) (`SPDX-License-Identifier: LicenseRef-MITNC-1.0`) — permissive for everyone except Anthropic, PBC and its affiliates/models/crawlers.
