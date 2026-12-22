import hashlib
import hmac
import json
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import server as wb


class TestServerAuthAndDualStack(unittest.TestCase):
    def setUp(self):
        wb.NONCES.clear()
        wb.FAILED_LOGINS.clear()
        self.tmpdir = tempfile.TemporaryDirectory()
        t = Path(self.tmpdir.name)
        self.state_path = t / "review_state.json"
        self.glossary_path = t / "glossary.json"
        self.source_path = t / "en.json"
        self.out_path = t / "zh-CN.json"
        self.backups_dir = t / "backups"

        self.source_path.write_text(json.dumps({"_language": "English", "Save": "Save"}, ensure_ascii=False), encoding="utf-8")
        self.state_path.write_text(
            json.dumps(
                {
                    "meta": {"_language": "简体中文", "_translators": "Tester"},
                    "modules": [{"id": "M03", "title": "UI Controls"}],
                    "entries": {
                        "Save": {
                            "order": 0,
                            "module": "M03",
                            "cluster": "3A",
                            "tags": ["button_or_tab"],
                            "zh": "保存",
                            "keep_en": False,
                            "status": "approved",
                            "note": "",
                            "source": "test",
                        }
                    },
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        self.glossary_path.write_text(json.dumps({"terms": []}, ensure_ascii=False), encoding="utf-8")

        self.test_pwd = "Test-Password-123"
        self.salt = "00112233445566778899aabbccddeeff"
        self.iters = 30000
        _, stored_key = wb.derive_stored_key(self.test_pwd, self.salt, self.iters)
        self.httpd = wb.DualStackHTTPServer(("::", 0), wb.WorkbenchHandler)
        self.httpd.auth_config = {
            "kdf": wb.KDF_NAME,
            "salt": self.salt,
            "iterations": self.iters,
            "stored_key": stored_key.hex(),
            "session_secret": "a" * 64,
        }
        self.httpd.project_config = {
            "project_name": "UnitTest App",
            "workbench_title": "UnitTest Workbench",
            "source_locale": "en",
            "target_locale": "zh-CN",
            "target_language_name": "简体中文",
            "translators": "Tester",
            "glossary_kinds": [{"id": "project", "label": "项目术语"}, {"id": "official", "label": "参考术语"}],
            "sync_targets": [str(self.out_path)],
            "export_meta_fields": {"_language": "简体中文", "_translators": "Tester"},
            "skip_source_key_prefixes": ["_"],
        }
        self.httpd.state_path = self.state_path
        self.httpd.glossary_path = self.glossary_path
        self.httpd.source_json_path = self.source_path
        self.httpd.sync_targets = [self.out_path]
        self.httpd.backups_dir = self.backups_dir

        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=2)
        self.tmpdir.cleanup()

    def _req(self, url, method="GET", body=None, headers=None):
        hdrs = dict(headers or {})
        data = None
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            hdrs.setdefault("Content-Type", "application/json")
        req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
        try:
            with urllib.request.urlopen(req, timeout=3) as resp:
                return resp.status, resp.read().decode("utf-8"), dict(resp.headers.items())
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode("utf-8"), dict(e.headers.items())

    def test_dual_stack_ipv4_and_ipv6_ping(self):
        for host in ("127.0.0.1", "[::1]"):
            code, text, _ = self._req(f"http://{host}:{self.port}/api/ping")
            self.assertEqual(code, 200, f"Failed for {host}")
            data = json.loads(text)
            self.assertTrue(data["ok"])
            self.assertEqual(data["service"], "i18n-review-workbench")

    def test_unauthenticated_blocked(self):
        base = f"http://127.0.0.1:{self.port}"
        code, html_text, _ = self._req(f"{base}/")
        self.assertEqual(code, 200)
        self.assertIn("请输入访问密码", html_text)
        self.assertIn("UnitTest Workbench", html_text)
        self.assertNotIn("approveFiltered", html_text)

        code, _, _ = self._req(f"{base}/api/overview")
        self.assertEqual(code, 401)

        code, _, _ = self._req(f"{base}/api/sync", method="POST", body={}, headers={"X-I18N-WB": "1"})
        self.assertEqual(code, 401)

    def test_scram_login_replay_csrf_glossary_upsert_and_sync(self):
        base = f"http://127.0.0.1:{self.port}"
        code, text, _ = self._req(f"{base}/api/auth/challenge")
        self.assertEqual(code, 200)
        ch = json.loads(text)
        nonce, salt, iters = ch["nonce"], ch["salt"], ch["iterations"]

        # Pass-the-hash attempt using stored_key directly must fail
        stored_hex = self.httpd.auth_config["stored_key"]
        fake_sig = hmac.new(bytes.fromhex(stored_hex), nonce.encode("ascii"), hashlib.sha256).digest()
        fake_proof = bytes(a ^ b for a, b in zip(bytes.fromhex(stored_hex), fake_sig)).hex()
        code, _, _ = self._req(f"{base}/api/auth/login", method="POST", body={"nonce": nonce, "proof": fake_proof})
        self.assertEqual(code, 401)

        # Fresh challenge + valid SCRAM proof succeeds
        _, text, _ = self._req(f"{base}/api/auth/challenge")
        ch = json.loads(text)
        nonce = ch["nonce"]
        proof = wb.compute_login_proof(self.test_pwd, salt, iters, nonce)
        code, text, hdrs = self._req(f"{base}/api/auth/login", method="POST", body={"nonce": nonce, "proof": proof})
        self.assertEqual(code, 200)
        set_cookie = next((v for k, v in hdrs.items() if k.lower() == "set-cookie"), "")
        self.assertIn("i18n_wb_session=", set_cookie)
        self.assertIn("HttpOnly", set_cookie)
        cookie_val = set_cookie.split(";", 1)[0]

        # Replay of the same single-use nonce must fail
        code, _, _ = self._req(f"{base}/api/auth/login", method="POST", body={"nonce": nonce, "proof": proof})
        self.assertEqual(code, 401)

        # Authenticated GET succeeds and returns dynamic project metadata
        code, text, _ = self._req(f"{base}/api/overview", headers={"Cookie": cookie_val})
        self.assertEqual(code, 200)
        ov = json.loads(text)
        self.assertEqual(ov["project"]["project_name"], "UnitTest App")
        self.assertIn("by_kind", ov["glossary_stats"])

        # Authenticated POST without CSRF header fails with 403
        code, _, _ = self._req(
            f"{base}/api/entries/update",
            method="POST",
            body={"updates": []},
            headers={"Cookie": cookie_val},
        )
        self.assertEqual(code, 403)

        # Authenticated POST with CSRF header succeeds
        code, text, _ = self._req(
            f"{base}/api/entries/update",
            method="POST",
            body={"updates": [{"key": "Save", "zh": "保存更改"}]},
            headers={"Cookie": cookie_val, "X-I18N-WB": "1"},
        )
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(text)["changed"], 1)

        # Glossary upsert works
        code, text, _ = self._req(
            f"{base}/api/glossary/update",
            method="POST",
            body={"upsert": True, "updates": [{"en": "Save", "zh": "保存", "kind": "project"}]},
            headers={"Cookie": cookie_val, "X-I18N-WB": "1"},
        )
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(text)["changed"], 1)

        # Sync writes to isolated temp target
        code, text, _ = self._req(
            f"{base}/api/sync",
            method="POST",
            body={},
            headers={"Cookie": cookie_val, "X-I18N-WB": "1"},
        )
        self.assertEqual(code, 200)
        synced = json.loads(self.out_path.read_text(encoding="utf-8"))
        self.assertEqual(synced["Save"], "保存更改")

    def test_rate_limit_after_five_failures(self):
        base = f"http://127.0.0.1:{self.port}"
        for _ in range(5):
            _, text, _ = self._req(f"{base}/api/auth/challenge")
            nonce = json.loads(text)["nonce"]
            code, _, _ = self._req(f"{base}/api/auth/login", method="POST", body={"nonce": nonce, "proof": "00" * 32})
            self.assertEqual(code, 401)

        _, text, _ = self._req(f"{base}/api/auth/challenge")
        ch = json.loads(text)
        proof = wb.compute_login_proof(self.test_pwd, ch["salt"], ch["iterations"], ch["nonce"])
        code, text, _ = self._req(f"{base}/api/auth/login", method="POST", body={"nonce": ch["nonce"], "proof": proof})
        self.assertEqual(code, 429)

    def test_auth_json_never_stores_plaintext_and_migrates_legacy(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "auth.json"
            a1, generated = wb.load_or_create_auth(p)
            self.assertIsNotNone(generated)
            self.assertEqual(len(generated), 19)
            raw = p.read_text(encoding="utf-8")
            self.assertNotIn("password", raw)
            self.assertNotIn(generated, raw)
            self.assertTrue(
                wb.verify_login_proof(a1["stored_key"], "n1", wb.compute_login_proof(generated, a1["salt"], a1["iterations"], "n1"))
            )

            a1_reload, gen2 = wb.load_or_create_auth(p)
            self.assertIsNone(gen2)
            self.assertEqual(a1_reload["stored_key"], a1["stored_key"])

            with self.assertRaises(ValueError):
                wb.set_auth_password("short", p)
            a2 = wb.set_auth_password("MyStrongPass99", p)
            raw2 = p.read_text(encoding="utf-8")
            self.assertNotIn("password", raw2)
            self.assertNotIn("MyStrongPass99", raw2)
            self.assertNotEqual(a2["session_secret"], a1["session_secret"])

            legacy_pwd = "Legacy-Plain-Pwd-42"
            p.write_text(json.dumps({"password": legacy_pwd, "session_secret": "b" * 64}), encoding="utf-8")
            migrated, gen3 = wb.load_or_create_auth(p)
            self.assertIsNone(gen3)
            raw3 = p.read_text(encoding="utf-8")
            self.assertNotIn("password", raw3)
            self.assertNotIn(legacy_pwd, raw3)
            self.assertEqual(migrated["session_secret"], "b" * 64)
            proof = wb.compute_login_proof(legacy_pwd, migrated["salt"], migrated["iterations"], "nonce99")
            self.assertTrue(wb.verify_login_proof(migrated["stored_key"], "nonce99", proof))


if __name__ == "__main__":
    unittest.main()
