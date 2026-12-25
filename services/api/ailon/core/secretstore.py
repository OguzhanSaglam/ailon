"""secret_reference çözümleyici. Tanımlar yalnızca referans tutar, değerin kendisini değil.

    local://ad                  AILON'un şifreli kasası (AES-256-GCM)
    vault://mount/yol/anahtar   HashiCorp Vault KV v2; yol ailon/<org_id>/ altına sabitlenir
    env://AILON_SECRET_AD       yalnızca AILON_SECRET_ önekli ortam değişkenleri
"""
import os
import re
from uuid import UUID

import httpx

from .config import settings
from .errors import invalid
from .security import decrypt

_REF = re.compile(r"^(local://[\w.-]{1,200}|vault://[\w-]+(/[\w.-]+)+/[\w.-]+|env://AILON_SECRET_[A-Z0-9_]+)$")


def check_reference(ref: str | None) -> str | None:
    if not ref:
        return None
    if not _REF.match(ref) or "/.." in ref:
        raise invalid("secret_reference local://ad, vault://mount/yol/anahtar veya env://AILON_SECRET_AD biçiminde olmalı; "
                      "secret değerinin kendisi buraya yazılmaz.")
    return ref


async def resolve(conn, org_id: UUID | str, ref: str | None) -> str | None:
    if not ref:
        return None
    check_reference(ref)
    scheme, rest = ref.split("://", 1)
    if scheme == "local":
        r = await conn.fetchrow("SELECT ciphertext FROM secrets WHERE name = $1", rest)
        if not r:
            raise invalid(f"Secret bulunamadı: {ref}")
        return decrypt(r["ciphertext"], f"{org_id}:{rest}")
    if scheme == "env":
        value = os.environ.get(rest)
        if value is None:
            raise invalid(f"Ortam değişkeni tanımlı değil: {rest}")
        return value
    if not settings().vault_addr:
        raise invalid("Vault yapılandırılmamış (VAULT_ADDR).")
    mount, *path, key = rest.split("/")
    async with httpx.AsyncClient(timeout=5) as c:
        r = await c.get(f"{settings().vault_addr}/v1/{mount}/data/ailon/{org_id}/{'/'.join(path)}",
                        headers={"X-Vault-Token": settings().vault_token})
    if r.status_code != 200 or key not in r.json()["data"]["data"]:
        raise invalid(f"Vault'ta secret bulunamadı: {ref}")
    return r.json()["data"]["data"][key]
