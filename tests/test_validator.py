import json
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from validator import build_export_dict, validate_entry, sync_to_targets


class TestValidator(unittest.TestCase):
    def test_keep_en_is_always_valid(self):
        res = validate_entry("^ERR_[A-Z0-9_]+$", "", keep_en=True)
        self.assertEqual(res["errors"], [])
        self.assertEqual(res["warnings"], [])

    def test_empty_zh_has_no_error(self):
        res = validate_entry("Buy {0} for {1} credits", "", keep_en=False)
        self.assertEqual(res["errors"], [])

    def test_placeholder_mismatch_is_error(self):
        res = validate_entry("Buy {0} for {1} credits", "购买 {0}", keep_en=False)
        self.assertEqual(
            res["errors"],
            ["占位符不匹配: 原文 ['{0}', '{1}'] vs 译文 ['{0}']"],
        )

    def test_named_placeholder_mismatch_is_error(self):
        ok_res = validate_entry("Formula: {BaseRate} * {Multiplier}", "公式：{BaseRate} * {Multiplier}")
        self.assertEqual(ok_res["errors"], [])
        bad_res = validate_entry("Formula: {BaseRate} * {Multiplier}", "公式：{基础倍率} * {Multiplier}")
        self.assertTrue(any("命名占位符" in e for e in bad_res["errors"]))

    def test_placeholder_reordered_is_valid(self):
        res = validate_entry("{0} of {1} tasks", "共 {1} 项任务中的 {0} 项", keep_en=False)
        self.assertEqual(res["errors"], [])

    def test_plural_placeholder_omission_allowed(self):
        ok_res = validate_entry(" · {0} filter{1}", " · {0} 个筛选", keep_en=False)
        self.assertEqual(ok_res["errors"], [])
        bad_res = validate_entry(" · {0} filter{1}", " · 个筛选", keep_en=False)
        self.assertTrue(bad_res["errors"])

    def test_newline_mismatch_is_error(self):
        res = validate_entry("Title\nLine two\nLine three", "标题\n第二行", keep_en=False)
        self.assertIn("换行符 \\n 数量不一致: 原文 2 vs 译文 1", res["errors"])

    def test_symbol_warning_when_missing(self):
        res = validate_entry("Settings › Language", "设置 语言", keep_en=False)
        self.assertEqual(res["errors"], [])
        self.assertTrue(any("›" in w for w in res["warnings"]))

    def test_build_export_dict_preserves_case_and_order_and_meta(self):
        ordered_keys = ["10 min", "10 Min", "Buy {0} for {1}", "^regex$", "Untranslated", "Good"]
        entries_map = {
            "10 min": {"zh": "10 分钟", "keep_en": False, "status": "approved"},
            "10 Min": {"zh": "10 分钟（标题）", "keep_en": False, "status": "approved"},
            "Buy {0} for {1}": {"zh": "购买 {0}", "keep_en": False, "status": "pending_review"},
            "^regex$": {"zh": "不应导出", "keep_en": True, "status": "approved"},
            "Untranslated": {"zh": "草稿", "keep_en": False, "status": "untranslated"},
            "Good": {"zh": "不错", "keep_en": False, "status": "pending_review"},
        }
        meta = {"_language": "简体中文", "_translators": "Contributor", "_note": "ignored"}
        exported = build_export_dict(ordered_keys, entries_map, meta)
        keys = list(exported.keys())
        self.assertEqual(len(keys), len(ordered_keys) + 2)
        self.assertEqual(keys[:2], ["_language", "_translators"])
        self.assertNotIn("_note", exported)
        self.assertEqual(keys[2:], ordered_keys)
        self.assertEqual(exported["_language"], "简体中文")
        self.assertEqual(exported["_translators"], "Contributor")
        self.assertEqual(exported["10 min"], "10 分钟")
        self.assertEqual(exported["10 Min"], "10 分钟（标题）")
        self.assertEqual(exported["Buy {0} for {1}"], "")
        self.assertEqual(exported["^regex$"], "")
        self.assertEqual(exported["Untranslated"], "")
        self.assertEqual(exported["Good"], "不错")

    def test_build_export_dict_without_meta_fields(self):
        exported = build_export_dict(
            ["Save"],
            {"Save": {"zh": "保存", "keep_en": False, "status": "approved"}},
            {"_language": "简体中文"},
            export_meta_fields={},
        )
        self.assertEqual(list(exported.keys()), ["Save"])

    def test_sync_to_targets_atomic_utf8_no_bom(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            en_path = t / "en.json"
            state_path = t / "review_state.json"
            out_a = t / "repo" / "zh-CN.json"
            out_b = t / "app" / "zh-CN.json"

            en_data = {"_language": "English", "_note": "x", "10 min": "10 min", "10 Min": "10 Min"}
            en_path.write_text(json.dumps(en_data, ensure_ascii=False, indent=2), encoding="utf-8")

            state_data = {
                "meta": {"_language": "简体中文", "_translators": "Contributor"},
                "entries": {
                    "10 min": {"zh": "10 分钟", "keep_en": False, "status": "approved"},
                    "10 Min": {"zh": "10 分钟", "keep_en": False, "status": "pending_review"},
                },
            }
            state_path.write_text(json.dumps(state_data, ensure_ascii=False, indent=2), encoding="utf-8")

            report = sync_to_targets(state_path, en_path, [out_a, out_b])
            self.assertEqual(report["exported_count"], 2)
            self.assertEqual(report["total_keys"], 2)
            raw = out_a.read_bytes()
            self.assertFalse(raw.startswith(b"\xef\xbb\xbf"))
            self.assertEqual(raw, out_b.read_bytes())
            loaded = json.loads(raw.decode("utf-8"))
            self.assertEqual(loaded["_language"], "简体中文")
            self.assertEqual(loaded["10 min"], "10 分钟")
            self.assertEqual(loaded["10 Min"], "10 分钟")


if __name__ == "__main__":
    unittest.main()
