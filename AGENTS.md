# AGENTS.md — AI Agent & Secondary Development Guide

This file is written for **AI coding/translation agents** (and human developers extending `i18n-review-workbench`). Follow these contracts, schemas, and safety rules so automation stays deterministic, lossless, and compatible with the interactive web UI.

---

## 1. Architecture & File Map

```text
i18n-review-workbench/
├── server.py                     # Dual-stack HTTP server, PBKDF2-SCRAM auth, REST API
├── web/index.html                # Single-file mobile-first vanilla HTML/CSS/JS workbench UI
├── config.example.json           # Public config template (copy to gitignored config.json)
├── examples/
│   ├── sample_en.json            # Synthetic source locale strings for demo/tests
│   └── sample_glossary.json      # Synthetic glossary demonstrating forbidden/alternatives
├── scripts/
│   ├── project_config.py         # Config resolver (arg -> I18N_WB_CONFIG -> config.json -> example)
│   ├── validator.py              # Validation + atomic key-order-preserving JSON exporter
│   ├── extract_reference.py      # .po / .json / Godot 4 .pck/.exe -> reference_dict.json
│   ├── init_project.py           # Source JSON + optional ref dict -> review_state.json + glossary.json
│   ├── export_batch.py           # Filter & chunk entries -> data/batches/in_<prefix>_N.json
│   ├── apply_batch.py            # Validate, backup, merge out_*.json -> review_state.json + sync
│   └── import_and_audit.py       # Import existing target JSON & tag format/regex/term issues
├── tests/                        # stdlib unittest suite (validator, auth/dual-stack, pipeline)
├── start-workbench.bat           # Windows launcher (dual-stack + --open)
└── data/                         # GITIGNORED runtime directory (state, glossary, auth, backups, batches)
```

---

## 2. Standard AI Localization SOP

When asked to localize a project using this workbench, execute these phases in order:

1. **Configure**: Ensure `config.json` exists (copy from `config.example.json` if missing) with accurate `source_json`, `sync_targets`, `export_meta_fields`, and `validation` rules.
2. **Extract Reference Dictionary (optional)**: If the game/app already has an official translation in `.po`, `.json`, or Godot 4 `.pck`/`.exe`, run:
   ```bash
   python scripts/extract_reference.py --config config.json --po path/to/official.po
   ```
3. **Initialize or Import**:
   - New translation: `python scripts/init_project.py --config config.json`
   - Existing translation patch/audit: `python scripts/import_and_audit.py --config config.json --target-json path/to/existing.json`
4. **Align Glossary First**: Review `data/glossary.json`. Lock official terms and decide project-specific terms (add `"alternatives"` and `"forbidden"` lists where helpful) *before* bulk translation.
5. **Parallel Batch Translate / Fix**:
   - Export manageable chunks (e.g. 80–150 items per worker):
     ```bash
     python scripts/export_batch.py --config config.json --status untranslated --chunk-size 120 --prefix wave1
     # Or export flagged terminology mismatches for context-aware repair:
     python scripts/export_batch.py --config config.json --status question --tag term_mismatch --chunk-size 120 --prefix termfix
     ```
   - Have each AI worker read `data/batches/in_<prefix>_N.json` and emit `data/batches/out_<prefix>_N.json` as a flat `{exact_source_key: translated_string}` JSON object.
   - Merge atomically (aborts on any placeholder/newline validation error; automatically backs up `review_state.json`):
     ```bash
     python scripts/apply_batch.py --config config.json --files out_wave1_1.json out_wave1_2.json --source ai_wave1
     # For audit repair passes that overwrite previously approved/question entries:
     python scripts/apply_batch.py --config config.json --files out_termfix_1.json --allow-overwrite --target-status approved --clear-tags term_mismatch --source ai_termfix
     ```
6. **Verify**: Run `python -m unittest discover -s tests -v`, inspect diffs in target files, and confirm no unintended keys changed order or encoding.

---

## 3. Data Contracts & JSON Schemas

### `data/review_state.json`
```json
{
  "meta": {
    "_language": "简体中文",
    "_translators": "Contributor",
    "project_name": "Sample App",
    "source_locale": "en",
    "target_locale": "zh-CN"
  },
  "modules": [
    { "id": "M01", "title": "技术保留与格式串" }
  ],
  "entries": {
    "Processed {0} item{1}": {
      "order": 0,
      "module": "M04",
      "cluster": "4B · 占位符与动态模板",
      "tags": ["has_placeholders", "plural_placeholder"],
      "zh": "已处理 {0} 项",
      "keep_en": false,
      "status": "pending_review",
      "note": "",
      "source": "ai_batch"
    }
  }
}
```
Valid `status` values: `"untranslated"`, `"pending_review"`, `"question"`, `"approved"`.

### `data/glossary.json`
```json
{
  "terms": [
    {
      "en": "Workspace",
      "zh": "工作区",
      "kind": "project",
      "group": "Core UI",
      "status": "approved",
      "source": "manual",
      "alternatives": ["工作空间"],
      "forbidden": ["作业空间"],
      "note": "Primary container."
    }
  ]
}
```
- `kind` values map to `config.json`'s `glossary_kinds` IDs (the UI renders filter options and grouped sections dynamically).
- `forbidden` triggers `term_mismatch` warnings in `scripts/import_and_audit.py` when a source key matches `en` (word-boundary, case-insensitive) and the translation lacks `zh`/`alternatives` while containing a forbidden substring.

### `data/batches/in_<prefix>_N.json` (output of `export_batch.py`)
Array of objects:
```json
[
  {
    "key": "Open Workspace",
    "current_zh": "",
    "module": "M03",
    "cluster": "3A · 界面按钮与短标签",
    "tags": ["button_or_tab"],
    "note": "",
    "matched_terms": [
      { "en": "Workspace", "zh": "工作区", "kind": "project", "forbidden": ["作业空间"] }
    ]
  }
]
```

### `data/batches/out_<prefix>_N.json` (input to `apply_batch.py`)
Flat JSON object mapping **exact** source keys (case-sensitive!) to translated strings. Omit keys that should remain unchanged during repair passes:
```json
{
  "Open Workspace": "打开工作区"
}
```

### `data/reference_dict.json` (output of `extract_reference.py`)
```json
{
  "source": "path/to/official.po",
  "exact_count": 123,
  "exact": { "Save": "保存" },
  "lower": { "save": { "msgid": "Save", "msgstr": "保存" } }
}
```

---

## 4. Translation Safety Guardrails for AI Workers

1. **Never blind regex find-and-replace.** Always inspect the source key in context before fixing terminology (e.g., `"copy"` = duplicate vs `"dungeon"` = dungeon; `"light"` = UI theme vs brightness). Use `audit_ignore_exact_keys` in `config.json` for legitimate homographs.
2. **Preserve JSON key casing and order.** Use Python `json` (NOT PowerShell `ConvertFrom-Json`, which crashes on case-sensitive keys like `"10 min"` vs `"10 Min"`).
3. **Preserve placeholders exactly**:
   - Positional tokens (`{0}`, `{1}`, ...): keep count and IDs identical. Word-attached English suffix tokens (e.g. `item{1}`) may be omitted only when `allow_omitting_attached_suffix_placeholders` is `true`.
   - Named tokens (`{BaseRate}`, `{Name}`): always preserve verbatim.
4. **Preserve `\n` counts, leading/trailing spaces, and layout symbols** (`·`, `›`, `✓`, `▶`, `×`, `→`, `★`).
5. **Respect `keep_en: true`**: Regexes, URLs, format tokens, and internal identifiers must export as `""` (empty string) so the host app falls back to the original string.
6. **UTF-8 without BOM**: Always write JSON via `validator.atomic_write_utf8` or `encoding="utf-8"`.
7. **Concurrent safety**: Re-read `review_state.json` immediately before saving so live edits from the web UI are not overwritten, and keep timestamped backups in `data/backups/`.

---

## 5. HTTP API & Auth Contract (`server.py`)

Public endpoints:
- `GET /api/ping` → `{"ok": true, "service": "i18n-review-workbench"}`
- `GET /api/auth/challenge` → `{"nonce": "<hex>", "salt": "<hex>", "iterations": 30000}`
- `POST /api/auth/login` with `{"nonce": "...", "proof": "<hex>"}` → sets `HttpOnly; SameSite=Strict` cookie `i18n_wb_session`
- `POST /api/auth/logout` → clears session cookie

Protected endpoints (require valid `i18n_wb_session` cookie; all `POST` endpoints also require header `X-I18N-WB: 1`):
- `GET /api/overview` → project metadata, totals, module stats, dynamic `glossary_stats.by_kind`, `sync_targets`, `last_sync`
- `GET /api/glossary` → `{"terms": [...]}`
- `POST /api/glossary/update` → `{"updates": [...], "upsert": true|false}`
- `GET /api/entries?module=...&status=...&tag=...&q=...&limit=...` → filtered entries with live `validation` and `matched_terms`
- `POST /api/entries/update` → `{"updates": [{"key": "...", "zh": "...", "note": "...", "keep_en": false, "status": "approved"}]}`
- `POST /api/replace` → `{"find": "...", "replace": "...", "module": "ALL", "dry_run": true|false}`
- `POST /api/sync` → atomically exports `review_state.json` to all `sync_targets`

---

## 6. Secondary Development Guide

- **Add a new file format (YAML / CSV / PO / ResX / Android XML)**:
  - Add an importer in `scripts/extract_reference.py` returning `build_reference_dict(exact, source_label)`.
  - Add an exporter adapter alongside `sync_to_targets` in `scripts/validator.py` converting `build_export_dict(...)` into your target format while keeping `review_state.json` as the single source of truth.
- **Customize validation rules**:
  - Override regexes in `config.json` (`validation.placeholder_regex`, `validation.named_placeholder_regex`, `validation.attached_suffix_regex`, `validation.layout_symbols`).
  - For language-specific checks (e.g. CJK/Latin spacing, ICU MessageFormat, HTML/BBCode tag balancing), extend `validate_entry()` in `scripts/validator.py` and add regression tests in `tests/test_validator.py`.
- **Customize module & cluster routing**:
  - Add entries to `config.json`'s `modules` array (`{"id": "M10", "title": "Audio", "keywords": ["volume", "music"], "clusters": [{"title": "10A · Mixer", "keywords": ["mixer"]}]}`). `init_project.py` automatically matches custom rules before falling back to generic UI buckets and splits any bucket exceeding `--max-chunk` (default 60).
- **Avoid coupling to any single game or mod**:
  - Never hardcode paths, domains, or product-specific terminology into `server.py`, `web/index.html`, or `scripts/`. Keep project-specific overrides in gitignored `config.json` and `data/`.
- **Check JS syntax after editing `web/index.html` or `LOGIN_HTML`**:
  - Extract inline `<script>` contents and run `node --check <tmp.js>`.
- **Zero-dependency principle**:
  - Prefer Python 3 stdlib and vanilla browser APIs so users and AI agents can run the workbench anywhere without package installation.
