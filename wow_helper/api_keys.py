"""Encrypted local API key storage (Windows DPAPI), invite tokens, and secret redaction.

Never writes plaintext API keys to config JSON, traces, or logs. On Windows, stored keys
are encrypted via `CryptProtectData` bound to the current Windows user profile (zero extra
dependencies). On non-Windows platforms, keys fall back to a `0600` local file under the
ignored runtime directory.
"""

from __future__ import annotations

import base64
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import re
import time
import urllib.parse

from .chat import ChatError, read_json, write_json
from .runtime_paths import runtime_root

ENV_API_KEY = "WFH_API_KEY"
ENV_API_BASE_URL = "WFH_API_BASE_URL"
ENV_API_PROTOCOL = "WFH_API_PROTOCOL"

DEFAULT_CREDENTIAL_PATH = runtime_root() / "api-credentials.json"
INVITE_PREFIX = "wfh1:"
CREDENTIAL_VERSION = 1
MAX_KEY_LEN = 512
MAX_INVITE_LEN = 2048
MAX_LABEL_LEN = 48

_LABEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._ -]{0,47}$")
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")

_SECRET_PATTERNS = (
    re.compile(r"wfh1:[A-Za-z0-9_-]{8,}"),
    re.compile(r"wfh_(?:live|test)_[A-Za-z0-9_-]{8,}"),
    re.compile(r"sk-ant-[A-Za-z0-9_-]{8,}"),
    re.compile(r"sk-or-v1-[A-Za-z0-9_-]{8,}"),
    re.compile(r"sk-[A-Za-z0-9_-]{12,}"),
    re.compile(r"AIza[A-Za-z0-9_-]{16,}"),
    re.compile(r"(?i)(authorization\s*[:=]\s*bearer\s+)[^\s\"',;]+"),
    re.compile(r"(?i)(x-api-key\s*[:=]\s*)[^\s\"',;]+"),
)


def sanitize_key(raw: str) -> str:
    """Validate and trim a raw API key without echoing its value in error messages."""
    if not isinstance(raw, str):
        raise ChatError("Enter a valid API key.")
    cleaned = raw.strip()
    if not cleaned or len(cleaned) > MAX_KEY_LEN or _CONTROL_RE.search(cleaned) or any(ch.isspace() for ch in cleaned):
        raise ChatError("API key contains invalid characters or is empty.")
    return cleaned


def key_hint(raw: str) -> str:
    """Return a non-sensitive display hint like `wfh_…a1b2`."""
    cleaned = str(raw or "").strip()
    if not cleaned:
        return ""
    if len(cleaned) <= 10:
        return cleaned[:2] + "…" + cleaned[-2:]
    prefix = cleaned[:6] if cleaned.startswith(("sk-ant", "sk-or-")) else cleaned[:4]
    return f"{prefix}…{cleaned[-4:]}"


def validate_label(label: str | None) -> str:
    """Validate an optional safe display label (e.g. tester-01; never real names/emails)."""
    text = str(label or "").strip()
    if not text:
        return ""
    if len(text) > MAX_LABEL_LEN or not _LABEL_RE.fullmatch(text):
        raise ChatError("Label must be 1–48 letters, digits, spaces, dots, hyphens, or underscores.")
    return text


def validate_base_url(raw: str, *, allow_empty: bool = False) -> str:
    """Validate an API base URL. Requires HTTPS except for loopback testing."""
    text = str(raw or "").strip().rstrip("/")
    if not text:
        if allow_empty:
            return ""
        raise ChatError("Enter an HTTPS API endpoint URL.")
    if len(text) > 300 or _CONTROL_RE.search(text):
        raise ChatError("API endpoint URL is invalid.")
    parsed = urllib.parse.urlsplit(text)
    scheme = parsed.scheme.lower()
    host = (parsed.hostname or "").lower()
    if parsed.username or parsed.password:
        raise ChatError("API endpoint URL must not contain embedded credentials.")
    if parsed.query or parsed.fragment:
        raise ChatError("API endpoint URL must not include query parameters or fragments.")
    if not host:
        raise ChatError("API endpoint URL is missing a host name.")
    if scheme == "https":
        pass
    elif scheme == "http" and host in ("127.0.0.1", "localhost", "::1"):
        pass
    else:
        raise ChatError("API endpoint URL must use HTTPS (only localhost may use HTTP).")
    return text


def redact_secrets(text: str, *, extra_secrets: tuple[str, ...] | list[str] = ()) -> str:
    """Scrub API keys, invite tokens, and auth headers from any error or diagnostic string."""
    out = str(text or "")
    for secret in extra_secrets:
        if isinstance(secret, str) and len(secret) >= 6:
            out = out.replace(secret, "[redacted]")
    for pat in _SECRET_PATTERNS:
        if pat.groups:
            out = pat.sub(r"\1[redacted]", out)
        else:
            out = pat.sub("[redacted]", out)
    return out


def encode_invite_token(base_url: str, api_key: str, *, protocol: str = "anthropic", label: str = "") -> str:
    """Encode a single copy-pasteable tester invite string (`wfh1:...`) carrying URL, protocol, and key."""
    url = validate_base_url(base_url)
    key = sanitize_key(api_key)
    proto = str(protocol or "anthropic").strip().lower()
    if proto not in ("anthropic", "openai"):
        raise ChatError("Invite protocol must be 'anthropic' or 'openai'.")
    clean_label = validate_label(label)
    payload = {"v": 1, "u": url, "k": key, "p": proto}
    if clean_label:
        payload["l"] = clean_label
    raw = json.dumps(payload, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
    encoded = base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
    return INVITE_PREFIX + encoded


def parse_invite_token(raw: str) -> dict:
    """Decode and validate a `wfh1:...` tester invite string."""
    if not isinstance(raw, str):
        raise ChatError("Invite token is invalid.")
    text = raw.strip()
    if not text.startswith(INVITE_PREFIX) or len(text) > MAX_INVITE_LEN:
        raise ChatError("Invite token format is unrecognized.")
    body = text[len(INVITE_PREFIX):]
    if not body or not re.fullmatch(r"[A-Za-z0-9_-]+", body):
        raise ChatError("Invite token contains invalid characters.")
    pad = "=" * ((4 - len(body) % 4) % 4)
    try:
        decoded = base64.urlsafe_b64decode(body + pad)
        data = json.loads(decoded.decode("utf-8"))
    except (ValueError, UnicodeError):
        raise ChatError("Invite token could not be decoded. Check that the entire token was pasted.") from None
    if not isinstance(data, dict) or data.get("v") != 1:
        raise ChatError("Unsupported invite token version.")
    proto = str(data.get("p") or "anthropic").strip().lower()
    if proto not in ("anthropic", "openai"):
        raise ChatError("Invite token specifies an unsupported API protocol.")
    return {
        "base_url": validate_base_url(data.get("u", "")),
        "api_key": sanitize_key(data.get("k", "")),
        "protocol": proto,
        "label": validate_label(data.get("l", "")),
    }


def detect_key_input(raw: str) -> dict:
    """Classify one-paste tester invite strings and common BYOK key prefixes."""
    text = str(raw or "").strip()
    if not text:
        raise ChatError("Paste an invite token or API key first.")
    if text.startswith(INVITE_PREFIX):
        parsed = parse_invite_token(text)
        return {
            "kind": "invite",
            "access_mode": "sponsored",
            "preset": "gateway",
            **parsed,
        }
    key = sanitize_key(text)
    if key.startswith(("wfh_live_", "wfh_test_", "wfh_")):
        return {"kind": "gateway_key", "access_mode": "sponsored", "preset": "gateway", "api_key": key}
    if key.startswith("sk-ant-"):
        return {"kind": "byok_key", "access_mode": "byok", "preset": "anthropic", "protocol": "anthropic", "api_key": key}
    if key.startswith("sk-or-"):
        return {"kind": "byok_key", "access_mode": "byok", "preset": "openrouter", "protocol": "openai", "api_key": key}
    if key.startswith("AIza"):
        return {"kind": "byok_key", "access_mode": "byok", "preset": "gemini", "protocol": "openai", "api_key": key}
    if key.startswith("sk-"):
        return {"kind": "byok_key", "access_mode": "byok", "preset": "openai", "protocol": "openai", "api_key": key}
    return {"kind": "raw_key", "api_key": key}


# -- Windows DPAPI local encryption (stdlib ctypes, zero external packages) -----------------------

CRYPTPROTECT_UI_FORBIDDEN = 0x01


class _DataBlob(ctypes.Structure):
    _fields_ = [
        ("cbData", wintypes.DWORD),
        ("pbData", ctypes.POINTER(ctypes.c_char)),
    ]


def _dpapi_available() -> bool:
    return os.name == "nt"


def _dpapi_protect(plaintext: bytes, *, entropy: bytes = b"wow-forever-helper-api-v1") -> bytes:
    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    crypt32.CryptProtectData.argtypes = [
        ctypes.POINTER(_DataBlob),
        wintypes.LPCWSTR,
        ctypes.POINTER(_DataBlob),
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(_DataBlob),
    ]
    crypt32.CryptProtectData.restype = wintypes.BOOL
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p

    in_buf = ctypes.create_string_buffer(plaintext, len(plaintext))
    in_blob = _DataBlob(len(plaintext), in_buf)
    ent_buf = ctypes.create_string_buffer(entropy, len(entropy))
    ent_blob = _DataBlob(len(entropy), ent_buf)
    out_blob = _DataBlob()

    ok = crypt32.CryptProtectData(
        ctypes.byref(in_blob),
        "WoW Forever Helper API Key",
        ctypes.byref(ent_blob),
        None,
        None,
        CRYPTPROTECT_UI_FORBIDDEN,
        ctypes.byref(out_blob),
    )
    if not ok:
        raise ChatError("Windows could not encrypt the API key with DPAPI.")
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        if out_blob.pbData:
            kernel32.LocalFree(out_blob.pbData)


def _dpapi_unprotect(ciphertext: bytes, *, entropy: bytes = b"wow-forever-helper-api-v1") -> bytes:
    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    crypt32.CryptUnprotectData.argtypes = [
        ctypes.POINTER(_DataBlob),
        ctypes.c_void_p,
        ctypes.POINTER(_DataBlob),
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(_DataBlob),
    ]
    crypt32.CryptUnprotectData.restype = wintypes.BOOL
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p

    in_buf = ctypes.create_string_buffer(ciphertext, len(ciphertext))
    in_blob = _DataBlob(len(ciphertext), in_buf)
    ent_buf = ctypes.create_string_buffer(entropy, len(entropy))
    ent_blob = _DataBlob(len(entropy), ent_buf)
    out_blob = _DataBlob()

    ok = crypt32.CryptUnprotectData(
        ctypes.byref(in_blob),
        None,
        ctypes.byref(ent_blob),
        None,
        None,
        CRYPTPROTECT_UI_FORBIDDEN,
        ctypes.byref(out_blob),
    )
    if not ok:
        raise ChatError("Saved API key could not be decrypted for this Windows user. Paste your key again.")
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        if out_blob.pbData:
            kernel32.LocalFree(out_blob.pbData)


class CredentialStore:
    """Stores one API key encrypted at rest under ignored runtime storage, with env-var override."""

    def __init__(self, path: Path | str | None = None, *, use_dpapi: bool | None = None):
        self.path = Path(DEFAULT_CREDENTIAL_PATH if path is None else path)
        self._use_dpapi = _dpapi_available() if use_dpapi is None else bool(use_dpapi)

    def save(self, api_key: str) -> dict:
        clean = sanitize_key(api_key)
        payload = json.dumps({"api_key": clean}, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
        if self._use_dpapi:
            blob = _dpapi_protect(payload)
            scheme = "win_dpapi"
        else:
            blob = payload
            scheme = "file_0600"
        record = {
            "version": CREDENTIAL_VERSION,
            "scheme": scheme,
            "ciphertext_b64": base64.b64encode(blob).decode("ascii"),
            "key_hint": key_hint(clean),
            "updated_at": round(time.time(), 3),
        }
        write_json(self.path, record)
        if os.name != "nt":
            try:
                os.chmod(self.path, 0o600)
            except OSError:
                pass
        return {
            "present": True,
            "source": "stored",
            "scheme": scheme,
            "key_hint": record["key_hint"],
            "updated_at": record["updated_at"],
        }

    def clear(self) -> bool:
        try:
            self.path.unlink()
            return True
        except FileNotFoundError:
            return False
        except OSError:
            raise ChatError("Could not remove the saved API credential file.") from None

    def load(self, *, allow_env: bool = True) -> str | None:
        if allow_env:
            env_val = os.environ.get(ENV_API_KEY, "").strip()
            if env_val:
                return sanitize_key(env_val)
        if not self.path.is_file():
            return None
        record = read_json(self.path)
        if record.get("version") != CREDENTIAL_VERSION:
            raise ChatError("Saved API credential file is damaged or unsupported. Paste your key again.")
        scheme = record.get("scheme")
        b64 = record.get("ciphertext_b64")
        if not isinstance(b64, str) or not b64:
            raise ChatError("Saved API credential file is missing encrypted data.")
        try:
            raw = base64.b64decode(b64.encode("ascii"))
        except ValueError:
            raise ChatError("Saved API credential file is corrupted. Paste your key again.") from None
        if scheme == "win_dpapi":
            if not _dpapi_available():
                raise ChatError("Saved API key is Windows DPAPI encrypted and cannot be read on this OS.")
            plaintext = _dpapi_unprotect(raw)
        elif scheme == "file_0600":
            plaintext = raw
        else:
            raise ChatError("Unsupported API credential storage scheme.")
        try:
            data = json.loads(plaintext.decode("utf-8"))
        except (ValueError, UnicodeError):
            raise ChatError("Saved API credential payload could not be parsed.") from None
        key = data.get("api_key") if isinstance(data, dict) else None
        if not isinstance(key, str) or not key.strip():
            raise ChatError("Saved API credential payload is empty.")
        return sanitize_key(key)

    def status(self, *, allow_env: bool = True) -> dict:
        if allow_env:
            env_val = os.environ.get(ENV_API_KEY, "").strip()
            if env_val:
                return {
                    "present": True,
                    "source": "env",
                    "scheme": "environment",
                    "key_hint": key_hint(env_val),
                    "updated_at": None,
                }
        if not self.path.is_file():
            return {
                "present": False,
                "source": "none",
                "scheme": "win_dpapi" if self._use_dpapi else "file_0600",
                "key_hint": "",
                "updated_at": None,
            }
        record = read_json(self.path)
        if record.get("version") != CREDENTIAL_VERSION or not isinstance(record.get("ciphertext_b64"), str):
            return {
                "present": False,
                "source": "corrupt",
                "scheme": str(record.get("scheme") or "unknown"),
                "key_hint": "",
                "updated_at": None,
            }
        return {
            "present": True,
            "source": "stored",
            "scheme": str(record.get("scheme") or "unknown"),
            "key_hint": str(record.get("key_hint") or ""),
            "updated_at": record.get("updated_at"),
        }
