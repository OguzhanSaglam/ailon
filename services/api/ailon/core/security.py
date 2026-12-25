"""Parola, JWT, API key, yerel secret kasası ve PII maskeleme."""
import base64
import hashlib
import hmac
import os
import re
import secrets
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .config import settings
from .errors import AppError
from .i18n import t as _t

_N, _R, _P = 2**14, 8, 1


def hash_password(password: str) -> str:
    salt = os.urandom(16)
    key = hashlib.scrypt(password.encode(), salt=salt, n=_N, r=_R, p=_P)
    return "scrypt$" + base64.b64encode(salt).decode() + "$" + base64.b64encode(key).decode()


def verify_password(password: str, stored: str | None) -> bool:
    # Kullanıcı yoksa da aynı maliyet ödenir; süre farkı hesap varlığını sızdırmasın
    _, salt, key = (stored or "scrypt$AAAAAAAAAAAAAAAAAAAAAA==$" + "A" * 86 + "==").split("$")
    calc = hashlib.scrypt(password.encode(), salt=base64.b64decode(salt), n=_N, r=_R, p=_P)
    return hmac.compare_digest(calc, base64.b64decode(key)) and stored is not None


def issue_token(sub: str, kind: str, ttl: timedelta | None = None, **claims: Any) -> str:
    now = datetime.now(UTC)
    ttl = ttl or timedelta(minutes=settings().token_ttl_minutes)
    return jwt.encode({"sub": sub, "aud": kind, "iss": "ailon", "iat": now, "exp": now + ttl, **claims},
                      settings().jwt_secret, algorithm="HS256")


def read_token(token: str, kind: str) -> dict:
    try:
        return jwt.decode(token, settings().jwt_secret, algorithms=["HS256"], audience=kind, issuer="ailon")
    except jwt.PyJWTError as e:
        raise AppError("AUTHENTICATION_FAILED", _t("Your session is not valid or has expired."), 401) from e


def new_api_key() -> tuple[str, str, str]:
    key = "ailon_" + secrets.token_urlsafe(32)
    return key, key[:12], hash_api_key(key)


def hash_api_key(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


def _aes() -> AESGCM:
    return AESGCM(hashlib.sha256(b"ailon-secret-store:" + settings().master_key.encode()).digest())


def encrypt(value: str, context: str) -> bytes:
    nonce = os.urandom(12)
    return nonce + _aes().encrypt(nonce, value.encode(), context.encode())


def decrypt(blob: bytes, context: str) -> str:
    return _aes().decrypt(blob[:12], blob[12:], context.encode()).decode()


# --- PII maskeleme ---------------------------------------------------------
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]*\w")
_IBAN = re.compile(r"\bTR\d{2}(?:\s?\d{4}){5}\s?\d{2}\b")
_CARD = re.compile(r"\b\d(?:[ -]?\d){12,18}\b")
_TCKN = re.compile(r"\b[1-9]\d{10}\b")
_PHONE = re.compile(r"(?<!\d)(?:\+90|0)[ -]?\(?5\d{2}\)?[ -]?\d{3}[ -]?\d{2}[ -]?\d{2}(?!\d)")
_SECRET_KEYS = re.compile(r"pass(word)?|secret|token|api[_-]?key|authorization|credential|parola|sifre|şifre", re.IGNORECASE)


def _luhn(digits: str) -> bool:
    total = 0
    for i, c in enumerate(reversed(digits)):
        d = int(c)
        if i % 2:
            d = d * 2 - 9 if d > 4 else d * 2
        total += d
    return total % 10 == 0


def _tckn(d: str) -> bool:
    n = [int(c) for c in d]
    return (sum(n[0:9:2]) * 7 - sum(n[1:8:2])) % 10 == n[9] and sum(n[:10]) % 10 == n[10]


def redact_critical(text: str) -> str:
    """Kullanıcıya giden metinde de asla görünmemesi gerekenler: kart, IBAN, TCKN."""
    text = _IBAN.sub("[IBAN]", text)
    text = _TCKN.sub(lambda m: "[TCKN]" if _tckn(m.group()) else m.group(), text)

    def card(m: re.Match) -> str:
        digits = re.sub(r"\D", "", m.group())
        return "[KART]" if _luhn(digits) else m.group()
    return _CARD.sub(card, text)


def redact(value: Any) -> Any:
    """Trace, log ve denetim kayıtları için: iletişim bilgileri ve gizli alanlar da maskelenir."""
    if isinstance(value, str):
        return _PHONE.sub("[TELEFON]", _EMAIL.sub("[E-POSTA]", redact_critical(value)))
    if isinstance(value, dict):
        return {k: "[REDACTED]" if _SECRET_KEYS.search(str(k)) and isinstance(v, str) else redact(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [redact(v) for v in value]
    return value
