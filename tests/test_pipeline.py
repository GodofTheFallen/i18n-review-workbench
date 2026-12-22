import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from apply_batch import apply_batches
from export_batch import export_batches
from extract_reference import extract_from_source
from import_and_audit import import_and_audit
from init_project import init_project
from project_config import load_project_config


class TestGenericPipeline(unittest.TestCase):
    def test_end_to_end_pipeline_on_synthetic_examples(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            cfg_path = t / "config.json"
            po_path = t / "ref.po"
            po_path.write_text(
                'msgid "Save"\nmsgstr "保存"\n\nmsgid "Cancel"\nmsgstr "取消"\n',
                encoding="utf-8",
            )
            cfg_payload = {
                "project_name": "Pipeline Test",
                "source_json": str(ROOT / "examples" / "sample_en.json"),
                "sync_targets": [str(t / "out" / "zh-CN.json")],
                "reference_dict_json": str(t / "data" / "reference_dict.json"),
                "state_json": str(t / "data" / "review_state.json"),
                "glossary_json": str(t / "data" / "glossary.json"),
                "auth_json": str(t / "data" / "auth.json"),
                "backups_dir": str(t / "data" / "backups"),
                "batches_dir": str(t / "data" / "batches"),
                "export_meta_fields": {"_language": "简体中文", "_translators": "Tester"},
                "date_format_defaults": {"yyyy-MM-dd HH:mm": "yyyy-MM-dd HH:mm"},
                "keep_original_patterns": [r"^\^", r"^https?://"],
            }
            cfg_path.write_text(json.dumps(cfg_payload, ensure_ascii=False, indent=2), encoding="utf-8")
            cfg = load_project_config(cfg_path, root=t)

            # 1. Extract reference dictionary from .po
            ref_dict = extract_from_source(po_path=po_path)
            self.assertEqual(ref_dict["exact_count"], 2)
            Path(cfg["reference_dict_json"]).parent.mkdir(parents=True, exist_ok=True)
            Path(cfg["reference_dict_json"]).write_text(json.dumps(ref_dict, ensure_ascii=False), encoding="utf-8")

            # 2. Initialize project
            init_res = init_project(
                cfg,
                glossary_template=ROOT / "examples" / "sample_glossary.json",
                force=True,
            )
            self.assertEqual(init_res["total_keys"], 13)
            self.assertTrue((t / "out" / "zh-CN.json").exists())

            # 3. Export untranslated batches with glossary hints
            exported = export_batches(cfg, status="untranslated", chunk_size=5, prefix="demo")
            self.assertGreaterEqual(len(exported), 2)
            first_batch = json.loads(Path(exported[0]["file"]).read_text(encoding="utf-8"))
            self.assertIsInstance(first_batch, list)
            self.assertIn("matched_terms", first_batch[0])

            # 4. Apply a valid translation batch
            patch_file = t / "data" / "batches" / "out_demo_1.json"
            patch_file.write_text(
                json.dumps(
                    {
                        "Open Workspace": "打开工作区",
                        "Processed {0} item{1} in {2}s": "在 {2} 秒内处理了 {0} 项",
                        "Formula: {BaseRate} * {Multiplier}": "公式：{BaseRate} * {Multiplier}",
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            apply_res = apply_batches(cfg, files=[patch_file], source_label="test_batch")
            self.assertEqual(apply_res["applied"], 3)
            out_data = json.loads((t / "out" / "zh-CN.json").read_text(encoding="utf-8"))
            self.assertEqual(out_data["Save"], "保存")
            self.assertEqual(out_data["Open Workspace"], "打开工作区")
            self.assertEqual(out_data["^ERR_[A-Z0-9_]+$"], "")

            # 5. Import & audit catches forbidden glossary term, regex leak, and format mismatch
            bad_target = t / "existing_bad.json"
            bad_target.write_text(
                json.dumps(
                    {
                        "_language": "简体中文",
                        "Save": "保存",
                        "Open Workspace": "打开作业空间",
                        "Processed {0} item{1} in {2}s": "处理完成",
                        "^ERR_[A-Z0-9_]+$": "^错误码$",
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            report = import_and_audit(cfg, target_json=bad_target)
            self.assertEqual(len(report["regex_bugs"]), 1)
            self.assertEqual(report["format_error_count"], 1)
            self.assertIn("Workspace", report["term_issue_counts"])


if __name__ == "__main__":
    unittest.main()
