"""Server messages in English (source) and Turkish (messages_tr.py).

Requests use Accept-Language; without one, and in workers, the organization's `language` setting applies, then DEFAULT_LANGUAGE.
"""
import re
import time
from contextvars import ContextVar
from uuid import UUID

from . import db
from .config import settings
from .messages_tr import TR

LANGUAGES = ("en", "tr")
_lang: ContextVar[str | None] = ContextVar("ailon_lang", default=None)
_orgs: dict[str, tuple[str | None, float]] = {}


def t(message: str, *args) -> str:
    """Placeholders are positional ({}), so the call site keeps the English sentence readable."""
    text = TR.get(message, message) if language() == "tr" else message
    return text.format(*args) if args else text


def language() -> str:
    return _lang.get() or settings().default_language


def use(lang: str | None) -> None:
    _lang.set(lang if lang in LANGUAGES else None)


def from_header(value: str | None) -> str | None:
    """Best supported language in an Accept-Language header, or None."""
    best: tuple[float, str] | None = None
    for m in re.finditer(r"([A-Za-z]{2})(?:-[\w-]+)?\s*(?:;\s*q=([\d.]{1,5}))?\s*(?:,|$)", (value or "")[:200]):
        code = m.group(1).lower()
        try:
            q = float(m.group(2) or 1)
        except ValueError:
            continue
        if code in LANGUAGES and q > 0 and (best is None or q > best[0]):
            best = (q, code)
    return best[1] if best else None


async def use_org(org_id: UUID | str) -> None:
    """Switches to the organization's language; cached for a minute."""
    key = str(org_id)
    hit = _orgs.get(key)
    if not hit or hit[1] < time.monotonic():
        async with db.tenant(org_id) as conn:
            hit = (await conn.fetchval("SELECT settings->>'language' FROM organizations WHERE id = $1", org_id), time.monotonic() + 60)
        _orgs[key] = hit
    use(hit[0])


def forget_org(org_id: UUID | str) -> None:
    _orgs.pop(str(org_id), None)
