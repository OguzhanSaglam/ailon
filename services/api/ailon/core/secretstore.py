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
from .i18n import t as _t
from .security import decrypt

_REF = re.compile(r"^(local://[\w.-]{1,200}|vault://[\w-]+(/[\w.-]+)+/[\w.-]+|env://AILON_SECRET_[A-Z0-9_]+)$")


def check_reference(ref: str | None) -> str | None:
    if not ref:
        return None
    if not _REF.match(ref) or "/.." in ref:
        raise invalid(_t("secret_reference must look like local://name, vault://mount/path/key or env://AILON_SECRET_NAME; do not put the secret value itself here."))
    return ref


async def resolve(conn, org_id: UUID | str, ref: str | None) -> str | None:
    if not ref:
        return None
    check_reference(ref)
    scheme, rest = ref.split("://", 1)
    if scheme == "local":
        r = await conn.fetchrow("SELECT ciphertext FROM secrets WHERE name = $1", rest)
        if not r:
            raise invalid(_t("Secret not found: {}", ref))
        return decrypt(r["ciphertext"], f"{org_id}:{rest}")
    if scheme == "env":
        value = os.environ.get(rest)
        if value is None:
            raise invalid(_t("Environment variable is not set: {}", rest))
        return value
    if not settings().vault_addr:
        raise invalid(_t("Vault is not configured (VAULT_ADDR)."))
    mount, *path, key = rest.split("/")
    async with httpx.AsyncClient(timeout=5) as c:
        r = await c.get(f"{settings().vault_addr}/v1/{mount}/data/ailon/{org_id}/{'/'.join(path)}",
                        headers={"X-Vault-Token": settings().vault_token})
    if r.status_code != 200 or key not in r.json()["data"]["data"]:
        raise invalid(_t("Secret not found in Vault: {}", ref))
    return r.json()["data"]["data"][key]
