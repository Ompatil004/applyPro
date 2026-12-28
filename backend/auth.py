from __future__ import annotations

import hashlib
import hmac
import ipaddress
import os
import secrets
import time
from pathlib import Path
from typing import Optional

from fastapi import Request

from backend.config import DATA_DIR, is_cloud_mode
from backend.database import Database
from backend.models import AppSettings

SESSION_COOKIE_NAME = "autoapply_session"
_SECRET_FILE = DATA_DIR / ".session_secret"
_PBKDF2_ITERATIONS = 200_000
_MAX_ATTEMPTS = 5
_LOCKOUT_SECONDS = 60

_failed_attempts: dict[str, list[float]] = {}


def _get_session_secret(db: Optional[Database] = None) -> bytes:
    env_secret = os.environ.get("AUTOAPPLY_SESSION_SECRET")
    if env_secret:
        return env_secret.encode("utf-8")
    if db is not None:
        try:
            db_secret = db.get_kv("session_secret")
            if db_secret:
                return db_secret.strip().encode("utf-8")
        except Exception:
            pass
    _SECRET_FILE.parent.mkdir(parents=True, exist_ok=True)
    if _SECRET_FILE.exists():
        raw = _SECRET_FILE.read_text(encoding="utf-8").strip()
        if raw:
            if db is not None:
                try:
                    db.set_kv("session_secret", raw)
                except Exception:
                    pass
            return raw.encode("utf-8")
    generated = secrets.token_hex(32)
    _SECRET_FILE.write_text(generated, encoding="utf-8")
    if db is not None:
        try:
            db.set_kv("session_secret", generated)
        except Exception:
            pass
    return generated.encode("utf-8")


def hash_pin(pin: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", pin.encode("utf-8"), salt, _PBKDF2_ITERATIONS)
    return f"{salt.hex()}:{digest.hex()}"


def verify_pin(pin: str, stored_hash: str) -> bool:
    if not pin or not stored_hash or ":" not in stored_hash:
        return False
    try:
        salt_hex, digest_hex = stored_hash.split(":", 1)
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(digest_hex)
        actual = hashlib.pbkdf2_hmac("sha256", pin.encode("utf-8"), salt, _PBKDF2_ITERATIONS)
        return hmac.compare_digest(actual, expected)
    except Exception:
        return False


def create_session_token(pin_hash: str, ttl_seconds: int = 7 * 86400, db: Optional[Database] = None) -> str:
    exp = int(time.time()) + ttl_seconds
    ph_prefix = pin_hash[:16]
    payload = f"{exp}.{ph_prefix}"
    sig = hmac.new(_get_session_secret(db), payload.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"{payload}.{sig}"


def verify_session_token(token: Optional[str], pin_hash: str, db: Optional[Database] = None) -> bool:
    if not token or not pin_hash:
        return False
    parts = token.split(".")
    if len(parts) != 3:
        return False
    exp_str, ph_prefix, sig = parts
    if ph_prefix != pin_hash[:16]:
        return False
    try:
        if int(exp_str) < int(time.time()):
            return False
    except ValueError:
        return False
    payload = f"{exp_str}.{ph_prefix}"
    expected_sig = hmac.new(_get_session_secret(db), payload.encode("utf-8"), hashlib.sha256).hexdigest()
    return hmac.compare_digest(sig, expected_sig)


def is_local_request(request: Request) -> bool:
    # Reverse proxies / tunnels forward external traffic via localhost, so treat forwarded requests as remote
    if request.headers.get("x-forwarded-for") or request.headers.get("forwarded") or request.headers.get("cf-connecting-ip"):
        return False
    host = request.client.host if request.client else ""
    if host in {"127.0.0.1", "::1", "localhost", "testclient"}:
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def is_https_request(request: Request) -> bool:
    proto = request.headers.get("x-forwarded-proto", "").split(",")[0].strip().lower()
    return proto == "https" or request.url.scheme == "https"


def is_request_unlocked(request: Request, settings: AppSettings, db: Optional[Database] = None) -> bool:
    if not settings.pin_enabled or not settings.pin_hash:
        return True
    if not is_cloud_mode() and is_local_request(request) and not settings.require_pin_on_localhost:
        return True
    token = request.cookies.get(SESSION_COOKIE_NAME)
    return verify_session_token(token, settings.pin_hash, db=db)


def bootstrap_env_pin(db: Database) -> None:
    """Initialize PIN lock from AUTOAPPLY_ACCESS_PIN env var when deployed if no PIN is configured yet."""
    env_pin = os.environ.get("AUTOAPPLY_ACCESS_PIN", "").strip()
    if len(env_pin) < 4:
        return
    settings = db.get_settings()
    if not settings.pin_hash:
        settings.pin_enabled = True
        settings.pin_hash = hash_pin(env_pin)
        if is_cloud_mode():
            settings.require_pin_on_localhost = True
        db.save_settings(settings)


def client_rate_key(request: Request) -> str:
    fwd = request.headers.get("x-forwarded-for", "").split(",")[0].strip()
    if fwd:
        return fwd
    return request.client.host if request.client else "unknown"


def is_rate_limited(key: str) -> bool:
    now = time.time()
    recent = [t for t in _failed_attempts.get(key, []) if now - t < _LOCKOUT_SECONDS]
    _failed_attempts[key] = recent
    return len(recent) >= _MAX_ATTEMPTS


def record_failed_attempt(key: str) -> None:
    now = time.time()
    recent = [t for t in _failed_attempts.get(key, []) if now - t < _LOCKOUT_SECONDS]
    recent.append(now)
    _failed_attempts[key] = recent


def clear_failed_attempts(key: str) -> None:
    _failed_attempts.pop(key, None)
