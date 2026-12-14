"""本地密钥静态加密（API Key 落库保护）与轻量本地角色会话管理（零外部密码库依赖）。"""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
import secrets
import sqlite3
import time
from pathlib import Path
from typing import Any

from backend.app.config import get_settings
from backend.app.db.connection import append_audit

ENC_PREFIX = "enc:v1:"


def _get_master_key() -> bytes:
    """获取或自动生成本地主密钥（优先环境变量 PLATFORM_SECRET_KEY，其次 var/.local_secret）。"""
    env_key = os.environ.get("PLATFORM_SECRET_KEY", "").strip()
    if env_key:
        return hashlib.sha256(env_key.encode("utf-8")).digest()
    settings = get_settings()
    settings.var_dir.mkdir(parents=True, exist_ok=True)
    key_file: Path = settings.var_dir / ".local_secret"
    if key_file.is_file():
        raw = key_file.read_text(encoding="utf-8").strip()
        if raw:
            return hashlib.sha256(raw.encode("utf-8")).digest()
    generated = secrets.token_hex(32)
    key_file.write_text(generated, encoding="utf-8")
    return hashlib.sha256(generated.encode("utf-8")).digest()


def _keystream(master_key: bytes, nonce: bytes, length: int) -> bytes:
    out = bytearray()
    counter = 0
    while len(out) < length:
        block = hashlib.sha256(master_key + nonce + counter.to_bytes(4, "big")).digest()
        out.extend(block)
        counter += 1
    return bytes(out[:length])


def encrypt_secret(plaintext: str) -> str:
    """使用随机 nonce + SHA256-CTR + HMAC-SHA256 加密敏感密钥，返回 `enc:v1:...`。"""
    val = (plaintext or "").strip()
    if not val:
        return ""
    if val.startswith(ENC_PREFIX):
        return val
    master = _get_master_key()
    nonce = secrets.token_bytes(16)
    pt = val.encode("utf-8")
    ks = _keystream(master, nonce, len(pt))
    ct = bytes(a ^ b for a, b in zip(pt, ks))
    mac = hmac.new(master, nonce + ct, hashlib.sha256).digest()[:16]
    token = base64.urlsafe_b64encode(nonce + mac + ct).decode("ascii")
    return f"{ENC_PREFIX}{token}"


def decrypt_secret(stored: str) -> str:
    """透明解密 `enc:v1:...` 密文；兼容旧版明文存储。"""
    val = (stored or "").strip()
    if not val:
        return ""
    if not val.startswith(ENC_PREFIX):
        return val
    try:
        raw = base64.urlsafe_b64decode(val[len(ENC_PREFIX) :].encode("ascii"))
        if len(raw) < 32:
            return ""
        nonce = raw[:16]
        mac = raw[16:32]
        ct = raw[32:]
        master = _get_master_key()
        expected_mac = hmac.new(master, nonce + ct, hashlib.sha256).digest()[:16]
        if not hmac.compare_digest(mac, expected_mac):
            return ""
        ks = _keystream(master, nonce, len(ct))
        pt = bytes(a ^ b for a, b in zip(ct, ks))
        return pt.decode("utf-8")
    except Exception:
        return ""


DEFAULT_TOKEN_TTL_SEC = 86400  # 24 小时会话有效期


def issue_session_token(user_id: str, username: str, role: str, *, ttl_sec: int = DEFAULT_TOKEN_TTL_SEC) -> str:
    exp_ts = int(time.time()) + max(60, int(ttl_sec))
    payload = f"{user_id}|{username}|{role}|{exp_ts}"
    sig = hmac.new(_get_master_key(), payload.encode("utf-8"), hashlib.sha256).hexdigest()[:24]
    raw = f"{payload}|{sig}".encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii")


def verify_session_token(token: str) -> dict[str, str] | None:
    try:
        decoded = base64.urlsafe_b64decode(token.encode("ascii")).decode("utf-8")
        parts = decoded.split("|")
        if len(parts) == 5:
            uid, uname, role, exp_str, sig = parts
            if int(exp_str) < int(time.time()):
                return None
            expected = hmac.new(_get_master_key(), f"{uid}|{uname}|{role}|{exp_str}".encode("utf-8"), hashlib.sha256).hexdigest()[:24]
            if not hmac.compare_digest(sig, expected):
                return None
            return {"user_id": uid, "username": uname, "role": role}
        # 向后兼容旧版 4 段 Token
        if len(parts) == 4:
            uid, uname, role, sig = parts
            expected = hmac.new(_get_master_key(), f"{uid}|{uname}|{role}".encode("utf-8"), hashlib.sha256).hexdigest()[:24]
            if not hmac.compare_digest(sig, expected):
                return None
            return {"user_id": uid, "username": uname, "role": role}
        return None
    except Exception:
        return None


ROLE_ALLOWED_ROUTES: dict[str, list[str]] = {
    "管理层": ["/", "/ops", "/demand", "/sop", "/aps", "/execution", "/config", "/governance"],
    "需求计划员": ["/", "/ops", "/demand", "/sop", "/config", "/governance"],
    "排程主管": ["/", "/ops", "/sop", "/aps", "/execution", "/governance"],
    "数据管理员": ["/", "/ops", "/config", "/demand", "/governance"],
}


def hash_password(password: str, salt: str = "agy-local") -> str:
    return "pbkdf2:" + hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 12000).hex()


def verify_password(password: str, stored_hash: str) -> bool:
    if stored_hash == "local-auth":
        return password in ("123456", "admin123", "local-auth")
    return hmac.compare_digest(hash_password(password), stored_hash)


def list_local_users(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT user_id, username, display_name, role, is_active, created_at FROM local_users WHERE is_active = 1 ORDER BY user_id"
    ).fetchall()
    return [{**dict(r), "allowed_routes": ROLE_ALLOWED_ROUTES.get(str(r["role"]), ["/"])} for r in rows]


def login_local_user(conn: sqlite3.Connection, *, username: str, password: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT user_id, username, display_name, role, password_hash FROM local_users WHERE username = ? AND is_active = 1",
        (username.strip(),),
    ).fetchone()
    if row is None or not verify_password(password, str(row["password_hash"] or "")):
        raise ValueError("账号或密码错误（演示默认密码为 123456）")
    role = str(row["role"])
    token = issue_session_token(str(row["user_id"]), str(row["username"]), role)
    append_audit(
        conn,
        actor=str(row["display_name"]),
        action_type="用户密码登录",
        target_obj=f"{row['display_name']} ({role})",
        before_val="",
        after_val=f"role={role}",
        approval_status="已生效",
        notes="标准 RBAC 会话登录",
    )
    return {
        "user_id": str(row["user_id"]),
        "username": str(row["username"]),
        "display_name": str(row["display_name"]),
        "role": role,
        "allowed_routes": ROLE_ALLOWED_ROUTES.get(role, ["/"]),
        "token": token,
    }


def switch_local_user(conn: sqlite3.Connection, *, username: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT user_id, username, display_name, role FROM local_users WHERE username = ? AND is_active = 1",
        (username.strip(),),
    ).fetchone()
    if row is None:
        raise ValueError(f"未找到有效本地账号：{username}")
    role = str(row["role"])
    token = issue_session_token(str(row["user_id"]), str(row["username"]), role)
    append_audit(
        conn,
        actor=str(row["display_name"]),
        action_type="切换本地角色会话",
        target_obj=f"{row['display_name']} ({role})",
        before_val="",
        after_val=f"role={role}",
        approval_status="已生效",
        notes="轻量化多角色视角切换",
    )
    return {
        "user_id": str(row["user_id"]),
        "username": str(row["username"]),
        "display_name": str(row["display_name"]),
        "role": role,
        "allowed_routes": ROLE_ALLOWED_ROUTES.get(role, ["/"]),
        "token": token,
    }
