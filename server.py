#!/usr/bin/env python3
"""Local / dual-stack HTTP server for the generic AI-collaborative i18n review workbench."""

from __future__ import annotations

import argparse
import getpass
import hashlib
import hmac
import html
import json
import mimetypes
import re
import secrets
import shutil
import socket
import sys
import threading
import time
import urllib.request
import webbrowser
from datetime import datetime
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parent
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

from project_config import get_public_project_info, load_project_config, resolve_path
from validator import atomic_write_utf8, sync_to_targets, validate_entry

WEB_DIR = ROOT / "web"

MAX_BACKUPS = 30
LOCK = threading.Lock()
LAST_SYNC: dict[str, Any] | None = None

# Auth constants
SESSION_COOKIE_NAME = "i18n_wb_session"
CSRF_HEADER_NAME = "X-I18N-WB"
LEGACY_CSRF_HEADER_NAME = "X-Nova-WB"
SESSION_TTL_SECONDS = 30 * 24 * 3600  # 30 days
NONCE_TTL_SECONDS = 120
MAX_NONCES = 500
RATE_LIMIT_WINDOW = 600  # 10 minutes
RATE_LIMIT_MAX_FAILS = 5
PBKDF2_ITERATIONS = 30000
KDF_NAME = "pbkdf2-hmac-sha256-scram"
PWD_ALPHABET = "abcdefghijkmnopqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789"

AUTH_LOCK = threading.Lock()
NONCES: dict[str, float] = {}
FAILED_LOGINS: dict[str, list[float]] = {}

# Module-level default config (overridden on server instance when running main() or tests)
PROJECT_CONFIG = load_project_config(root=ROOT)
AUTH_JSON = resolve_path(PROJECT_CONFIG, PROJECT_CONFIG["auth_json"])

LOGIN_HTML = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0, viewport-fit=cover" />
<title>登录 · __WB_TITLE__</title>
<style>
  :root {
    color-scheme: light dark;
    --bg: #0f1419; --card: #171e26; --border: #2c3846; --text: #e6edf3;
    --muted: #8b9bb0; --accent: #3b82f6; --accent-hover: #2563eb;
    --red: #ef4444; --input-bg: #11171d;
    accent-color: var(--accent);
  }
  @media (prefers-color-scheme: light) {
    :root {
      --bg: #f4f6f9; --card: #ffffff; --border: #dbe2ea; --text: #18202c;
      --muted: #5d6c7e; --accent: #2563eb; --accent-hover: #1d4ed8;
      --red: #dc2626; --input-bg: #f8fafc;
    }
  }
  * { box-sizing: border-box; }
  body {
    margin: 0; min-height: 100vh; min-height: 100dvh; display: flex; align-items: center; justify-content: center;
    padding: max(16px, env(safe-area-inset-top, 0px)) max(16px, env(safe-area-inset-right, 0px)) max(16px, env(safe-area-inset-bottom, 0px)) max(16px, env(safe-area-inset-left, 0px));
    background: var(--bg); color: var(--text);
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "Microsoft YaHei", "PingFang SC", sans-serif;
    overflow-wrap: break-word;
  }
  .card {
    width: 100%; max-width: 400px; background: var(--card); border: 1px solid var(--border);
    border-radius: 14px; padding: 28px 22px; box-shadow: 0 12px 32px rgba(0,0,0,0.28);
  }
  h1 { margin: 0 0 6px 0; font-size: 18px; text-wrap: balance; }
  p { margin: 0 0 18px 0; font-size: 13px; color: var(--muted); line-height: 1.5; }
  label { display: block; font-size: 12px; color: var(--muted); margin-bottom: 6px; }
  .pwd-row { display: flex; gap: 8px; margin-bottom: 14px; align-items: stretch; }
  .pwd-input {
    flex: 1; min-width: 0; padding: 10px 12px; font-size: 1rem; min-block-size: 48px;
    border-radius: 8px; border: 1px solid var(--border); background: var(--input-bg); color: var(--text);
  }
  .pwd-input:focus-visible { outline: 2px solid var(--accent); outline-offset: 1px; border-color: var(--accent); }
  .toggle-btn {
    width: auto; min-inline-size: 64px; min-block-size: 48px; padding: 0 12px; font-size: 13px;
    font-weight: 500; border: 1px solid var(--border); border-radius: 8px;
    background: var(--input-bg); color: var(--text); cursor: pointer; white-space: nowrap;
  }
  .toggle-btn:hover { border-color: var(--accent); }
  .submit-btn {
    width: 100%; min-block-size: 48px; padding: 10px 14px; font-size: 1rem; font-weight: 600;
    border: none; border-radius: 8px; background: var(--accent); color: #fff; cursor: pointer;
  }
  .submit-btn:hover { background: var(--accent-hover); }
  .submit-btn:disabled { opacity: 0.6; cursor: not-allowed; }
  .err { color: var(--red); font-size: 13px; margin-top: 10px; min-height: 18px; }
  .hint { margin-top: 16px; font-size: 12px; color: var(--muted); line-height: 1.5; }
  code { overflow-wrap: anywhere; }
</style>
</head>
<body>
  <form class="card" id="loginForm">
    <h1>__WB_TITLE__</h1>
    <p>请输入访问密码以继续。采用加盐 PBKDF2 + SCRAM 挑战应答验证，服务端不存储且网络不传输明文密码。</p>
    <label for="pwd">访问密码</label>
    <div class="pwd-row">
      <input class="pwd-input" id="pwd" type="password" autocomplete="current-password" autocorrect="off" autocapitalize="none" spellcheck="false" enterkeyhint="go" autofocus required placeholder="输入访问密码" />
      <button class="toggle-btn" id="togglePwd" type="button" aria-pressed="false" aria-controls="pwd">显示</button>
    </div>
    <button class="submit-btn" id="submitBtn" type="submit">登录</button>
    <div class="err" id="errMsg" role="alert" aria-live="polite"></div>
    <div class="hint">密码已通过加盐 PBKDF2-HMAC-SHA256 单向哈希存于 data/auth.json，可用 <code>python server.py --set-password</code> 交互式重设。</div>
  </form>
<script>
// Pure-JS SHA-256, HMAC-SHA256 & PBKDF2-HMAC-SHA256 (works on plain HTTP origins where crypto.subtle is unavailable)
const SHA256_K = new Uint32Array([
  0x428a2f98,0x71374491,0xb5c0fbcf,0xe9b5dba5,0x3956c25b,0x59f111f1,0x923f82a4,0xab1c5ed5,
  0xd807aa98,0x12835b01,0x243185be,0x550c7dc3,0x72be5d74,0x80deb1fe,0x9bdc06a7,0xc19bf174,
  0xe49b69c1,0xefbe4786,0x0fc19dc6,0x240ca1cc,0x2de92c6f,0x4a7484aa,0x5cb0a9dc,0x76f988da,
  0x983e5152,0xa831c66d,0xb00327c8,0xbf597fc7,0xc6e00bf3,0xd5a79147,0x06ca6351,0x14292967,
  0x27b70a85,0x2e1b2138,0x4d2c6dfc,0x53380d13,0x650a7354,0x766a0abb,0x81c2c92e,0x92722c85,
  0xa2bfe8a1,0xa81a664b,0xc24b8b70,0xc76c51a3,0xd192e819,0xd6990624,0xf40e3585,0x106aa070,
  0x19a4c116,0x1e376c08,0x2748774c,0x34b0bcb5,0x391c0cb3,0x4ed8aa4a,0x5b9cca4f,0x682e6ff3,
  0x748f82ee,0x78a5636f,0x84c87814,0x8cc70208,0x90befffa,0xa4506ceb,0xbef9a3f7,0xc67178f2
]);
const _SHA_W = new Uint32Array(64);
function sha256Bytes(bytes) {
  const rotr = (n, x) => (x >>> n) | (x << (32 - n));
  const len = bytes.length;
  const bitLen = len * 8;
  const paddedLen = Math.ceil((len + 9) / 64) * 64;
  const padded = new Uint8Array(paddedLen);
  padded.set(bytes);
  padded[len] = 0x80;
  const dv = new DataView(padded.buffer);
  dv.setUint32(paddedLen - 8, Math.floor(bitLen / 0x100000000), false);
  dv.setUint32(paddedLen - 4, bitLen >>> 0, false);

  let h0 = 0x6a09e667, h1 = 0xbb67ae85, h2 = 0x3c6ef372, h3 = 0xa54ff53a;
  let h4 = 0x510e527f, h5 = 0x9b05688c, h6 = 0x1f83d9ab, h7 = 0x5be0cd19;
  const w = _SHA_W;
  for (let i = 0; i < paddedLen; i += 64) {
    for (let j = 0; j < 16; j++) w[j] = dv.getUint32(i + j * 4, false);
    for (let j = 16; j < 64; j++) {
      const s0 = rotr(7, w[j-15]) ^ rotr(18, w[j-15]) ^ (w[j-15] >>> 3);
      const s1 = rotr(17, w[j-2]) ^ rotr(19, w[j-2]) ^ (w[j-2] >>> 10);
      w[j] = (w[j-16] + s0 + w[j-7] + s1) >>> 0;
    }
    let a=h0,b=h1,c=h2,d=h3,e=h4,f=h5,g=h6,h=h7;
    for (let j = 0; j < 64; j++) {
      const S1 = rotr(6,e) ^ rotr(11,e) ^ rotr(25,e);
      const ch = (e & f) ^ ((~e) & g);
      const temp1 = (h + S1 + ch + SHA256_K[j] + w[j]) >>> 0;
      const S0 = rotr(2,a) ^ rotr(13,a) ^ rotr(22,a);
      const maj = (a & b) ^ (a & c) ^ (b & c);
      const temp2 = (S0 + maj) >>> 0;
      h=g; g=f; f=e; e=(d + temp1) >>> 0; d=c; c=b; b=a; a=(temp1 + temp2) >>> 0;
    }
    h0=(h0+a)>>>0; h1=(h1+b)>>>0; h2=(h2+c)>>>0; h3=(h3+d)>>>0;
    h4=(h4+e)>>>0; h5=(h5+f)>>>0; h6=(h6+g)>>>0; h7=(h7+h)>>>0;
  }
  const out = new Uint8Array(32);
  const ov = new DataView(out.buffer);
  [h0,h1,h2,h3,h4,h5,h6,h7].forEach((val, idx) => ov.setUint32(idx * 4, val, false));
  return out;
}
function bytesToHex(b) {
  return Array.from(b, x => x.toString(16).padStart(2, "0")).join("");
}
function hexToBytes(hex) {
  const out = new Uint8Array(hex.length / 2);
  for (let i = 0; i < out.length; i++) out[i] = parseInt(hex.slice(i * 2, i * 2 + 2), 16);
  return out;
}
function utf8Bytes(str) {
  return new TextEncoder().encode(str);
}
function hmacSha256Bytes(keyBytes, msgBytes) {
  let key = keyBytes;
  if (key.length > 64) key = sha256Bytes(key);
  const inner = new Uint8Array(64 + msgBytes.length);
  const outer = new Uint8Array(96);
  for (let i = 0; i < 64; i++) {
    const kb = i < key.length ? key[i] : 0;
    inner[i] = kb ^ 0x36;
    outer[i] = kb ^ 0x5c;
  }
  inner.set(msgBytes, 64);
  outer.set(sha256Bytes(inner), 64);
  return sha256Bytes(outer);
}
function pbkdf2HmacSha256(pwdBytes, saltBytes, iterations) {
  const block = new Uint8Array(saltBytes.length + 4);
  block.set(saltBytes);
  block[saltBytes.length + 3] = 1;
  let u = hmacSha256Bytes(pwdBytes, block);
  const dk = new Uint8Array(u);
  for (let i = 1; i < iterations; i++) {
    u = hmacSha256Bytes(pwdBytes, u);
    for (let j = 0; j < 32; j++) dk[j] ^= u[j];
  }
  return dk;
}
function computeScramProofHex(pwd, saltHex, iterations, nonce) {
  const saltedPwd = pbkdf2HmacSha256(utf8Bytes(pwd), hexToBytes(saltHex), iterations);
  const clientKey = hmacSha256Bytes(saltedPwd, utf8Bytes("Client Key"));
  const storedKey = sha256Bytes(clientKey);
  const authSig = hmacSha256Bytes(storedKey, utf8Bytes(nonce));
  const proof = new Uint8Array(32);
  for (let i = 0; i < 32; i++) proof[i] = clientKey[i] ^ authSig[i];
  return bytesToHex(proof);
}

document.getElementById("togglePwd").addEventListener("click", () => {
  const pwdEl = document.getElementById("pwd");
  const btn = document.getElementById("togglePwd");
  const showing = pwdEl.type === "text";
  pwdEl.type = showing ? "password" : "text";
  btn.setAttribute("aria-pressed", String(!showing));
  btn.textContent = showing ? "显示" : "隐藏";
  pwdEl.focus({ preventScroll: true });
});

document.getElementById("loginForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const btn = document.getElementById("submitBtn");
  const errEl = document.getElementById("errMsg");
  const pwd = document.getElementById("pwd").value;
  errEl.textContent = "";
  btn.disabled = true;
  btn.textContent = "验证中…";
  try {
    const cr = await fetch("/api/auth/challenge", { cache: "no-store" });
    if (!cr.ok) throw new Error("无法获取登录挑战码");
    const { nonce, salt, iterations } = await cr.json();
    const proof = computeScramProofHex(pwd, salt, iterations, nonce);
    const lr = await fetch("/api/auth/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ nonce, proof }),
    });
    const data = await lr.json();
    if (!lr.ok) {
      errEl.textContent = data.error || "登录失败";
      return;
    }
    location.reload();
  } catch (err) {
    errEl.textContent = err.message || "网络错误";
  } finally {
    btn.disabled = false;
    btn.textContent = "登录";
  }
});
</script>
</body>
</html>
"""


def _render_login_html(title: str) -> str:
    return LOGIN_HTML.replace("__WB_TITLE__", html.escape(title))


def _generate_password() -> str:
    raw = "".join(secrets.choice(PWD_ALPHABET) for _ in range(16))
    return f"{raw[0:4]}-{raw[4:8]}-{raw[8:12]}-{raw[12:16]}"


def derive_stored_key(password: str, salt_hex: str, iterations: int = PBKDF2_ITERATIONS) -> tuple[bytes, bytes]:
    """Derive SCRAM (client_key, stored_key) via PBKDF2-HMAC-SHA256."""
    salted_pwd = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt_hex), iterations)
    client_key = hmac.new(salted_pwd, b"Client Key", hashlib.sha256).digest()
    stored_key = hashlib.sha256(client_key).digest()
    return client_key, stored_key


def _build_auth_record(password: str, session_secret: str | None = None) -> dict[str, Any]:
    salt_hex = secrets.token_hex(16)
    _, stored_key = derive_stored_key(password, salt_hex, PBKDF2_ITERATIONS)
    return {
        "kdf": KDF_NAME,
        "salt": salt_hex,
        "iterations": PBKDF2_ITERATIONS,
        "stored_key": stored_key.hex(),
        "session_secret": session_secret or secrets.token_hex(32),
    }


def load_or_create_auth(auth_path: Path = AUTH_JSON) -> tuple[dict[str, Any], str | None]:
    """Load auth verifier (auto-migrating any legacy plaintext password). Returns (auth_config, newly_generated_pwd)."""
    if auth_path.exists():
        data = json.loads(auth_path.read_text(encoding="utf-8"))
        if (
            "password" not in data
            and data.get("stored_key")
            and data.get("salt")
            and data.get("iterations")
            and data.get("session_secret")
        ):
            return data, None
        if data.get("password"):
            migrated = _build_auth_record(str(data["password"]), data.get("session_secret"))
            atomic_write_utf8(auth_path, json.dumps(migrated, ensure_ascii=False, indent=2) + "\n")
            return migrated, None

    generated = _generate_password()
    record = _build_auth_record(generated)
    atomic_write_utf8(auth_path, json.dumps(record, ensure_ascii=False, indent=2) + "\n")
    return record, generated


def set_auth_password(new_password: str, auth_path: Path = AUTH_JSON) -> dict[str, Any]:
    if len(new_password) < 8:
        raise ValueError("密码长度至少为 8 位")
    record = _build_auth_record(new_password)
    atomic_write_utf8(auth_path, json.dumps(record, ensure_ascii=False, indent=2) + "\n")
    return record


def compute_login_proof(password: str, salt_hex: str, iterations: int, nonce: str) -> str:
    """Client-side SCRAM proof: ClientKey XOR HMAC(StoredKey, nonce)."""
    client_key, stored_key = derive_stored_key(password, salt_hex, iterations)
    auth_sig = hmac.new(stored_key, nonce.encode("ascii"), hashlib.sha256).digest()
    return bytes(a ^ b for a, b in zip(client_key, auth_sig)).hex()


def verify_login_proof(stored_key_hex: str, nonce: str, proof_hex: str) -> bool:
    """Server-side SCRAM verification using only stored_key (never needs plaintext password)."""
    if len(proof_hex) != 64:
        return False
    try:
        proof_bytes = bytes.fromhex(proof_hex)
        stored_key = bytes.fromhex(stored_key_hex)
    except ValueError:
        return False
    auth_sig = hmac.new(stored_key, nonce.encode("ascii"), hashlib.sha256).digest()
    candidate_client_key = bytes(a ^ b for a, b in zip(proof_bytes, auth_sig))
    candidate_stored = hashlib.sha256(candidate_client_key).digest()
    return hmac.compare_digest(candidate_stored, stored_key)


def normalize_ip(ip: str) -> str:
    if ip.startswith("::ffff:"):
        return ip[7:]
    return ip


def create_session_token(session_secret: str, now_ts: int | None = None) -> str:
    ts_str = str(int(time.time()) if now_ts is None else int(now_ts))
    sig = hmac.new(session_secret.encode("ascii"), f"session:{ts_str}".encode("ascii"), hashlib.sha256).hexdigest()
    return f"{ts_str}.{sig}"


def verify_session_token(token: str, session_secret: str, now_ts: int | None = None) -> bool:
    if not token or "." not in token:
        return False
    ts_str, sig = token.split(".", 1)
    if not ts_str.isdigit():
        return False
    ts = int(ts_str)
    cur = int(time.time()) if now_ts is None else int(now_ts)
    if ts > cur + 60 or (cur - ts) > SESSION_TTL_SECONDS:
        return False
    expected = hmac.new(
        session_secret.encode("ascii"),
        f"session:{ts_str}".encode("ascii"),
        hashlib.sha256,
    ).hexdigest()
    return hmac.compare_digest(sig, expected)


def issue_nonce() -> str:
    now = time.monotonic()
    with AUTH_LOCK:
        expired = [n for n, exp in NONCES.items() if exp <= now]
        for n in expired:
            NONCES.pop(n, None)
        if len(NONCES) >= MAX_NONCES:
            oldest = sorted(NONCES.items(), key=lambda kv: kv[1])[: len(NONCES) - MAX_NONCES + 1]
            for n, _ in oldest:
                NONCES.pop(n, None)
        nonce = secrets.token_hex(16)
        NONCES[nonce] = now + NONCE_TTL_SECONDS
        return nonce


def consume_nonce(nonce: str) -> bool:
    if not nonce:
        return False
    now = time.monotonic()
    with AUTH_LOCK:
        exp = NONCES.pop(nonce, None)
        return exp is not None and exp > now


def is_ip_rate_limited(ip: str) -> bool:
    now = time.monotonic()
    with AUTH_LOCK:
        attempts = [t for t in FAILED_LOGINS.get(ip, []) if now - t < RATE_LIMIT_WINDOW]
        if attempts:
            FAILED_LOGINS[ip] = attempts
        else:
            FAILED_LOGINS.pop(ip, None)
        return len(attempts) >= RATE_LIMIT_MAX_FAILS


def record_login_failure(ip: str) -> None:
    now = time.monotonic()
    with AUTH_LOCK:
        attempts = [t for t in FAILED_LOGINS.get(ip, []) if now - t < RATE_LIMIT_WINDOW]
        attempts.append(now)
        FAILED_LOGINS[ip] = attempts


def clear_login_failures(ip: str) -> None:
    with AUTH_LOCK:
        FAILED_LOGINS.pop(ip, None)


def _backup_file(path: Path, backups_dir: Path, prefix: str) -> None:
    if not path.exists():
        return
    backups_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    dest = backups_dir / f"{prefix}-{ts}.json"
    shutil.copy2(path, dest)
    existing = sorted(backups_dir.glob(f"{prefix}-*.json"), key=lambda p: p.name, reverse=True)
    for old in existing[MAX_BACKUPS:]:
        try:
            old.unlink()
        except OSError:
            pass


def _compile_glossary_matcher(terms: list[dict[str, Any]]) -> list[tuple[re.Pattern[str], dict[str, Any]]]:
    pairs = []
    sorted_terms = sorted(terms, key=lambda t: len(t.get("en", "")), reverse=True)
    for t in sorted_terms:
        en = t.get("en", "")
        if not en:
            continue
        pat = re.compile(r"(?<![A-Za-z])" + re.escape(en) + r"(?![A-Za-z])", re.IGNORECASE)
        pairs.append((pat, t))
    return pairs


def _find_matched_terms(en_text: str, matcher: list[tuple[re.Pattern[str], dict[str, Any]]]) -> list[dict[str, str]]:
    hits = []
    seen = set()
    for pat, term in matcher:
        key = term["en"]
        if key in seen:
            continue
        if pat.search(en_text):
            seen.add(key)
            hits.append({
                "en": key,
                "zh": term.get("zh", ""),
                "kind": term.get("kind", "official"),
                "status": term.get("status", "pending_review"),
            })
        if len(hits) >= 12:
            break
    return hits


def _server_ctx(server: Any) -> dict[str, Any]:
    cfg = getattr(server, "project_config", None) or PROJECT_CONFIG
    return {
        "cfg": cfg,
        "state_path": getattr(server, "state_path", None) or resolve_path(cfg, cfg["state_json"]),
        "glossary_path": getattr(server, "glossary_path", None) or resolve_path(cfg, cfg["glossary_json"]),
        "source_json": getattr(server, "source_json_path", None) or resolve_path(cfg, cfg["source_json"]),
        "sync_targets": getattr(server, "sync_targets", None) or [resolve_path(cfg, t) for t in cfg.get("sync_targets", [])],
        "backups_dir": getattr(server, "backups_dir", None) or resolve_path(cfg, cfg["backups_dir"]),
    }


def _load_state(state_path: Path, cfg: dict[str, Any]) -> tuple[dict[str, Any], bool]:
    if not state_path.exists():
        return (
            {
                "meta": {
                    "_language": str(cfg.get("target_language_name", "简体中文")),
                    "_translators": str(cfg.get("translators", "Contributor")),
                },
                "modules": [],
                "entries": {},
            },
            False,
        )
    return json.loads(state_path.read_text(encoding="utf-8")), True


def _save_state(state_path: Path, backups_dir: Path, state: dict[str, Any]) -> None:
    _backup_file(state_path, backups_dir, "review_state")
    atomic_write_utf8(state_path, json.dumps(state, ensure_ascii=False, indent=2) + "\n")


def _load_glossary(glossary_path: Path) -> dict[str, Any]:
    if not glossary_path.exists():
        return {"terms": []}
    return json.loads(glossary_path.read_text(encoding="utf-8"))


def _save_glossary(glossary_path: Path, backups_dir: Path, glossary: dict[str, Any]) -> None:
    _backup_file(glossary_path, backups_dir, "glossary")
    atomic_write_utf8(glossary_path, json.dumps(glossary, ensure_ascii=False, indent=2) + "\n")


def build_overview(ctx: dict[str, Any]) -> dict[str, Any]:
    cfg = ctx["cfg"]
    vc = cfg.get("validation")
    state, initialized = _load_state(ctx["state_path"], cfg)
    glossary = _load_glossary(ctx["glossary_path"])
    entries = state.get("entries", {})
    modules_meta = state.get("modules", [])

    mod_stats: dict[str, dict[str, int]] = {
        m["id"]: {"total": 0, "approved": 0, "pending_review": 0, "question": 0, "untranslated": 0, "errors": 0}
        for m in modules_meta
    }
    totals = {"total": 0, "approved": 0, "pending_review": 0, "question": 0, "untranslated": 0, "errors": 0, "keep_en": 0}

    for k, e in entries.items():
        mid = e.get("module", "M03")
        st = e.get("status", "untranslated")
        if mid not in mod_stats:
            mod_stats[mid] = {"total": 0, "approved": 0, "pending_review": 0, "question": 0, "untranslated": 0, "errors": 0}
        mod_stats[mid]["total"] += 1
        totals["total"] += 1
        if st in mod_stats[mid]:
            mod_stats[mid][st] += 1
            totals[st] += 1
        if e.get("keep_en"):
            totals["keep_en"] += 1
        v = validate_entry(k, e.get("zh", ""), keep_en=bool(e.get("keep_en", False)), validation_config=vc)
        if v["errors"]:
            mod_stats[mid]["errors"] += 1
            totals["errors"] += 1

    modules_out = []
    for m in modules_meta:
        mid = m["id"]
        modules_out.append({
            "id": mid,
            "title": m["title"],
            **mod_stats[mid],
        })

    terms = glossary.get("terms", [])
    by_kind: dict[str, int] = {str(gk["id"]): 0 for gk in cfg.get("glossary_kinds", [])}
    g_stats: dict[str, Any] = {"total": len(terms), "approved": 0, "pending_review": 0, "question": 0}
    for t in terms:
        st = t.get("status", "pending_review")
        if st in g_stats:
            g_stats[st] += 1
        kd = str(t.get("kind", "official"))
        by_kind[kd] = by_kind.get(kd, 0) + 1
    g_stats["by_kind"] = by_kind

    return {
        "initialized": initialized,
        "project": get_public_project_info(cfg),
        "meta": state.get("meta", {}),
        "totals": totals,
        "modules": modules_out,
        "glossary_stats": g_stats,
        "sync_targets": [str(p) for p in ctx["sync_targets"]],
        "last_sync": LAST_SYNC,
    }


class DualStackHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True

    def __init__(self, server_address: tuple[str, int], RequestHandlerClass: type[BaseHTTPRequestHandler], bind_and_activate: bool = True):
        host = server_address[0]
        if ":" in host:
            self.address_family = socket.AF_INET6
        else:
            self.address_family = socket.AF_INET
        super().__init__(server_address, RequestHandlerClass, bind_and_activate=bind_and_activate)

    def server_bind(self) -> None:
        if self.address_family == socket.AF_INET6:
            try:
                self.socket.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
            except OSError:
                pass
        super().server_bind()


class WorkbenchHandler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: Any) -> None:
        pass

    def _client_ip(self) -> str:
        peer = normalize_ip(self.client_address[0] if self.client_address else "")
        if peer in ("127.0.0.1", "::1"):
            real_ip = (self.headers.get("X-Real-IP") or "").strip()
            if real_ip:
                return normalize_ip(real_ip)
        return peer

    def _is_authenticated(self) -> bool:
        auth = getattr(self.server, "auth_config", None)
        if not auth:
            return False
        raw_cookie = self.headers.get("Cookie", "")
        if not raw_cookie:
            return False
        cookie = SimpleCookie()
        try:
            cookie.load(raw_cookie)
        except Exception:
            return False
        morsel = cookie.get(SESSION_COOKIE_NAME)
        if not morsel:
            return False
        return verify_session_token(morsel.value, auth["session_secret"])

    def _has_csrf_header(self) -> bool:
        return (
            self.headers.get(CSRF_HEADER_NAME) == "1"
            or self.headers.get(LEGACY_CSRF_HEADER_NAME) == "1"
        )

    def _send_json(self, payload: Any, code: int = 200, extra_headers: dict[str, str] | None = None) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        if extra_headers:
            for k, v in extra_headers.items():
                self.send_header(k, v)
        self.end_headers()
        self.wfile.write(raw)

    def _send_html(self, html_text: str, code: int = 200) -> None:
        data = html_text.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _read_json(self) -> Any:
        length = int(self.headers.get("Content-Length", "0"))
        body = self.rfile.read(length) if length > 0 else b"{}"
        return json.loads(body.decode("utf-8"))

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        qs = parse_qs(parsed.query)
        ctx = _server_ctx(self.server)
        cfg = ctx["cfg"]

        # Public endpoints
        if path == "/api/ping":
            self._send_json({"ok": True, "service": "i18n-review-workbench"})
            return

        if path == "/api/auth/challenge":
            auth = getattr(self.server, "auth_config", None)
            if not auth:
                self._send_json({"error": "服务端鉴权配置缺失"}, code=500)
                return
            self._send_json({
                "nonce": issue_nonce(),
                "salt": auth["salt"],
                "iterations": auth["iterations"],
            })
            return

        # Auth gate
        if not self._is_authenticated():
            if path in ("/", "/index.html"):
                self._send_html(_render_login_html(cfg.get("workbench_title", "i18n Review Workbench")), code=200)
                return
            self._send_json({"error": "未登录或会话已过期", "need_auth": True}, code=401)
            return

        if path == "/" or path == "/index.html":
            index_file = WEB_DIR / "index.html"
            data = index_file.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)
            return

        if path == "/api/overview":
            with LOCK:
                self._send_json(build_overview(ctx))
            return

        if path == "/api/glossary":
            with LOCK:
                self._send_json(_load_glossary(ctx["glossary_path"]))
            return

        if path == "/api/entries":
            module = (qs.get("module") or [""])[0]
            status_filter = (qs.get("status") or [""])[0]
            tag_filter = (qs.get("tag") or [""])[0]
            q = (qs.get("q") or [""])[0].strip().lower()
            limit = int((qs.get("limit") or ["1000"])[0])
            vc = cfg.get("validation")

            with LOCK:
                state, _ = _load_state(ctx["state_path"], cfg)
                glossary = _load_glossary(ctx["glossary_path"])
                matcher = _compile_glossary_matcher(glossary.get("terms", []))
                items = []
                for k, e in state.get("entries", {}).items():
                    if module and module != "ALL" and e.get("module") != module:
                        continue
                    if status_filter and status_filter != "all" and e.get("status") != status_filter:
                        continue
                    tags = e.get("tags", [])
                    v = validate_entry(k, e.get("zh", ""), keep_en=bool(e.get("keep_en", False)), validation_config=vc)
                    if tag_filter and tag_filter != "all":
                        if tag_filter == "errors":
                            if not v["errors"] and not v["warnings"]:
                                continue
                        elif tag_filter not in tags:
                            continue
                    if q:
                        hay = f"{k}\n{e.get('zh', '')}\n{e.get('note', '')}\n{e.get('cluster', '')}".lower()
                        if q not in hay:
                            continue
                    items.append({
                        "key": k,
                        "order": e.get("order", 0),
                        "module": e.get("module", ""),
                        "cluster": e.get("cluster", ""),
                        "tags": tags,
                        "zh": e.get("zh", ""),
                        "keep_en": bool(e.get("keep_en", False)),
                        "status": e.get("status", "untranslated"),
                        "note": e.get("note", ""),
                        "source": e.get("source", ""),
                        "validation": v,
                        "matched_terms": _find_matched_terms(k, matcher),
                    })
                items.sort(key=lambda x: (x["cluster"], x["order"]))
                total_matched = len(items)
                if len(items) > limit:
                    items = items[:limit]
                self._send_json({"total": total_matched, "items": items})
            return

        safe_path = (WEB_DIR / path.lstrip("/")).resolve()
        if str(safe_path).startswith(str(WEB_DIR.resolve())) and safe_path.is_file():
            ctype = mimetypes.guess_type(str(safe_path))[0] or "application/octet-stream"
            data = safe_path.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return

        self._send_json({"error": "Not found"}, code=404)

    def do_POST(self) -> None:
        global LAST_SYNC
        parsed = urlparse(self.path)
        path = parsed.path
        ctx = _server_ctx(self.server)
        cfg = ctx["cfg"]

        # Public auth endpoints
        if path == "/api/auth/logout":
            self._send_json(
                {"ok": True},
                extra_headers={"Set-Cookie": f"{SESSION_COOKIE_NAME}=; Path=/; Max-Age=0; HttpOnly; SameSite=Strict"},
            )
            return

        try:
            payload = self._read_json()
        except Exception as exc:
            self._send_json({"error": f"Invalid JSON: {exc}"}, code=400)
            return

        if path == "/api/auth/login":
            ip = self._client_ip()
            if is_ip_rate_limited(ip):
                self._send_json({"error": "登录尝试过多，请 10 分钟后再试"}, code=429)
                return

            nonce = str(payload.get("nonce", ""))
            proof = str(payload.get("proof", ""))
            if not consume_nonce(nonce):
                record_login_failure(ip)
                self._send_json({"error": "挑战码无效或已过期，请重试"}, code=401)
                return

            auth = getattr(self.server, "auth_config", None)
            if not auth:
                self._send_json({"error": "服务端鉴权配置缺失"}, code=500)
                return

            if not verify_login_proof(auth["stored_key"], nonce, proof):
                record_login_failure(ip)
                self._send_json({"error": "密码错误"}, code=401)
                return

            clear_login_failures(ip)
            token = create_session_token(auth["session_secret"])
            self._send_json(
                {"ok": True},
                extra_headers={
                    "Set-Cookie": f"{SESSION_COOKIE_NAME}={token}; Path=/; Max-Age={SESSION_TTL_SECONDS}; HttpOnly; SameSite=Strict"
                },
            )
            return

        # Protected endpoints require valid session cookie + CSRF custom header
        if not self._is_authenticated():
            self._send_json({"error": "未登录或会话已过期", "need_auth": True}, code=401)
            return

        if not self._has_csrf_header():
            self._send_json({"error": f"缺少 CSRF 校验头 ({CSRF_HEADER_NAME})"}, code=403)
            return

        if path == "/api/glossary/update":
            updates = payload.get("updates", [])
            allow_upsert = bool(payload.get("upsert", False))
            with LOCK:
                glossary = _load_glossary(ctx["glossary_path"])
                terms = glossary.setdefault("terms", [])
                by_en = {t["en"]: t for t in terms if "en" in t}
                changed = 0
                for u in updates:
                    en = u.get("en")
                    if not en or not isinstance(en, str):
                        continue
                    if en in by_en:
                        t = by_en[en]
                        for field in ("zh", "status", "note", "kind", "group", "source"):
                            if field in u and isinstance(u[field], str):
                                t[field] = u[field]
                        for list_field in ("alternatives", "forbidden"):
                            if list_field in u and isinstance(u[list_field], list):
                                t[list_field] = [str(x) for x in u[list_field]]
                        changed += 1
                    elif allow_upsert:
                        default_kind = (cfg.get("glossary_kinds") or [{"id": "project"}])[0]["id"]
                        new_term = {
                            "en": en,
                            "zh": str(u.get("zh", "")),
                            "kind": str(u.get("kind", default_kind)),
                            "group": str(u.get("group", "Custom")),
                            "status": str(u.get("status", "pending_review")),
                            "source": str(u.get("source", "api_upsert")),
                            "alternatives": [str(x) for x in u.get("alternatives", [])] if isinstance(u.get("alternatives"), list) else [],
                            "forbidden": [str(x) for x in u.get("forbidden", [])] if isinstance(u.get("forbidden"), list) else [],
                            "note": str(u.get("note", "")),
                        }
                        terms.append(new_term)
                        by_en[en] = new_term
                        changed += 1
                if changed:
                    _save_glossary(ctx["glossary_path"], ctx["backups_dir"], glossary)
                self._send_json({"changed": changed, "glossary": glossary})
            return

        if path == "/api/entries/update":
            updates = payload.get("updates", [])
            vc = cfg.get("validation")
            with LOCK:
                state, _ = _load_state(ctx["state_path"], cfg)
                entries = state.get("entries", {})
                changed = 0
                results = []
                for u in updates:
                    key = u.get("key")
                    if key not in entries:
                        continue
                    e = entries[key]
                    if "zh" in u and isinstance(u["zh"], str):
                        e["zh"] = u["zh"]
                    if "keep_en" in u:
                        e["keep_en"] = bool(u["keep_en"])
                    if "status" in u and u["status"] in ("approved", "pending_review", "question", "untranslated"):
                        e["status"] = u["status"]
                    if "note" in u and isinstance(u["note"], str):
                        e["note"] = u["note"]
                    v = validate_entry(key, e.get("zh", ""), keep_en=bool(e.get("keep_en", False)), validation_config=vc)
                    results.append({"key": key, "validation": v, "status": e["status"]})
                    changed += 1
                if changed:
                    _save_state(ctx["state_path"], ctx["backups_dir"], state)
                self._send_json({"changed": changed, "results": results})
            return

        if path == "/api/replace":
            find_str = payload.get("find", "")
            replace_str = payload.get("replace", "")
            module = payload.get("module", "ALL")
            dry_run = bool(payload.get("dry_run", True))
            if not find_str:
                self._send_json({"error": "find 不能为空"}, code=400)
                return

            with LOCK:
                state, _ = _load_state(ctx["state_path"], cfg)
                entries = state.get("entries", {})
                hits = []
                for k, e in entries.items():
                    if module and module != "ALL" and e.get("module") != module:
                        continue
                    zh = e.get("zh", "")
                    if not zh or e.get("keep_en"):
                        continue
                    if find_str in zh:
                        new_zh = zh.replace(find_str, replace_str)
                        hits.append({"key": k, "module": e.get("module"), "before": zh, "after": new_zh})
                        if not dry_run:
                            e["zh"] = new_zh
                if not dry_run and hits:
                    _save_state(ctx["state_path"], ctx["backups_dir"], state)
                self._send_json({"dry_run": dry_run, "count": len(hits), "hits": hits[:200]})
            return

        if path == "/api/sync":
            with LOCK:
                try:
                    report = sync_to_targets(
                        ctx["state_path"],
                        ctx["source_json"],
                        ctx["sync_targets"],
                        export_meta_fields=cfg.get("export_meta_fields"),
                        validation_config=cfg.get("validation"),
                        skip_prefixes=cfg.get("skip_source_key_prefixes", ["_"]),
                    )
                    LAST_SYNC = report
                    self._send_json(report)
                except Exception as exc:
                    self._send_json({"error": str(exc)}, code=500)
            return

        self._send_json({"error": "Not found"}, code=404)


def _is_already_running(host: str, port: int) -> bool:
    probe_host = "127.0.0.1" if host in ("::", "0.0.0.0") else host
    url = f"http://{probe_host}:{port}/api/ping"
    try:
        with urllib.request.urlopen(url, timeout=1.0) as resp:
            if resp.status != 200:
                return False
            data = json.loads(resp.read().decode("utf-8"))
            return bool(data.get("ok"))
    except Exception:
        return False


def main() -> None:
    parser = argparse.ArgumentParser(description="Generic AI-collaborative i18n review workbench server")
    parser.add_argument("--config", help="Path to config JSON (defaults to config.json or config.example.json)")
    parser.add_argument("--host", default="127.0.0.1", help="Listen host ('::' for dual-stack IPv4+IPv6)")
    parser.add_argument("--port", type=int, default=18765)
    parser.add_argument("--open", action="store_true", help="Open workbench URL in default browser")
    parser.add_argument(
        "--set-password",
        dest="set_password",
        nargs="?",
        const="__PROMPT__",
        help="Set a new access password interactively (hidden input) or directly (min 8 chars) and exit",
    )
    args = parser.parse_args()

    cfg = load_project_config(args.config, root=ROOT)
    auth_path = resolve_path(cfg, cfg["auth_json"])
    state_path = resolve_path(cfg, cfg["state_json"])
    glossary_path = resolve_path(cfg, cfg["glossary_json"])
    source_json_path = resolve_path(cfg, cfg["source_json"])
    sync_targets = [resolve_path(cfg, t) for t in cfg.get("sync_targets", [])]
    backups_dir = resolve_path(cfg, cfg["backups_dir"])

    if args.set_password is not None:
        new_pwd = args.set_password
        if new_pwd == "__PROMPT__":
            new_pwd = getpass.getpass("请输入新访问密码（输入不回显，至少 8 位）: ")
            confirm = getpass.getpass("请再次输入新访问密码确认: ")
            if new_pwd != confirm:
                print("修改密码失败：两次输入的密码不一致")
                sys.exit(1)
        try:
            set_auth_password(new_pwd, auth_path)
        except ValueError as exc:
            print(f"修改密码失败：{exc}")
            sys.exit(1)
        print(f"已更新访问密码哈希并轮换会话密钥（不保存明文，旧会话将自动失效）：{auth_path}")
        return

    auth_config, newly_generated_pwd = load_or_create_auth(auth_path)
    local_url = f"http://127.0.0.1:{args.port}"
    public_url = str(cfg.get("public_url", "")).strip()
    title = cfg.get("workbench_title", "i18n Review Workbench")

    if _is_already_running(args.host, args.port):
        print(f"审阅工作台已在运行：{local_url}")
        if newly_generated_pwd is not None:
            print(f"首次生成访问密码（仅显示一次，磁盘仅存哈希）：{newly_generated_pwd}")
        else:
            print("访问密码：已加密存储（如需重设请运行 python server.py --set-password）")
        if args.open:
            webbrowser.open(local_url)
        return

    bound_mode = "IPv4 + IPv6 双栈" if args.host == "::" else args.host
    try:
        server = DualStackHTTPServer((args.host, args.port), WorkbenchHandler)
    except OSError as exc:
        if args.host == "::":
            print(f"警告：IPv6 双栈绑定失败（{exc}），回退到 IPv4 (0.0.0.0)")
            server = DualStackHTTPServer(("0.0.0.0", args.port), WorkbenchHandler)
            bound_mode = "IPv4 (0.0.0.0)"
        else:
            raise

    server.auth_config = auth_config  # type: ignore[attr-defined]
    server.project_config = cfg  # type: ignore[attr-defined]
    server.state_path = state_path  # type: ignore[attr-defined]
    server.glossary_path = glossary_path  # type: ignore[attr-defined]
    server.source_json_path = source_json_path  # type: ignore[attr-defined]
    server.sync_targets = sync_targets  # type: ignore[attr-defined]
    server.backups_dir = backups_dir  # type: ignore[attr-defined]

    print(f"{title} 已启动（{bound_mode}）")
    print(f"  配置来源：{cfg.get('_config_path') or '内置默认'}")
    print(f"  本机访问：{local_url}")
    if public_url:
        print(f"  外网访问：{public_url}")
    if newly_generated_pwd is not None:
        print(f"  首次生成访问密码（仅显示一次，磁盘仅存哈希）：{newly_generated_pwd}")
    else:
        print(f"  访问密码：已加盐 PBKDF2 哈希存储（{auth_path}，不含明文）")
    print("  重设密码：python server.py --set-password（交互隐藏输入）")
    print(f"  审阅进度自动保存至：{state_path}")
    print("按 Ctrl+C 或直接关闭此窗口即可停止服务。")
    if args.open:
        webbrowser.open(local_url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
