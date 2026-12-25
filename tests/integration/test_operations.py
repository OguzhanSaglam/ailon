"""AC-12 yedekten geri yükleme, AC-14 internetsiz paket, sözleşme ve kapasite."""
import json
import os
import shutil
import subprocess
from pathlib import Path

import httpx
import psycopg_compat as pg
import pytest
import yaml
from conftest import ADMIN, API, BASE, DB, ENV, ROOT, sql


def test_ac12_backup_and_restore(wa, tmp_path):
    """Canlı sistemin yedeği boş bir veritabanına yüklenir; uygulama rolü, RLS ve dosyalar çalışır durumda gelir."""
    g = wa.agent("Yedeklenen")
    wa.run(g["id"], "yedek mesajı")
    wa.c("POST", f"/knowledge-bases/{wa.kb}/documents/text", json={"filename": "yedek.txt", "text": "yedeklenen doküman"})
    wa.c.until(f"/knowledge-bases/{wa.kb}/documents", lambda r: all(d["processing_status"] in ("ready", "failed") for d in r["items"]))
    files = Path(ENV["STORAGE_PATH"])
    out = subprocess.run([ROOT / "deploy/backup.sh"], env={**os.environ, "BACKUP_DATABASE_URL": f"{ADMIN}/{DB}", "BACKUP_FILES_DIR": str(files), "BACKUP_DIR": str(tmp_path / "b")}, capture_output=True, text=True, check=True).stdout.strip()
    target = "ailon_restore"
    pg.run(f"{ADMIN}/postgres", f"DROP DATABASE IF EXISTS {target} WITH (FORCE)", f"CREATE DATABASE {target}")
    env = {**os.environ, "RESTORE_DATABASE_URL": f"{ADMIN}/{target}", "RESTORE_FILES_DIR": str(tmp_path / "f")}
    assert subprocess.run([ROOT / "deploy/restore.sh", out], env=env, capture_output=True).returncode == 2  # onaysız çalışmaz
    for _ in range(2):  # ikinci tur: dolu veritabanının üzerine
        r = subprocess.run([ROOT / "deploy/restore.sh", out, "--yes"], env=env, capture_output=True, text=True)
        assert r.returncode == 0, r.stderr[-2000:]
    for t in ("agents", "agent_versions", "agent_runs", "messages", "audit_logs", "document_chunks", "embeddings", "approvals", "secrets"):
        a, b = (pg.fetch(f"{ADMIN}/{d}", f"SELECT count(*) AS n FROM {t}")[0]["n"] for d in (DB, target))
        assert a == b, t
    app = ENV["DATABASE_URL"].replace(DB, target)
    org = sql("SELECT id FROM organizations WHERE slug = 'alfa'")[0]["id"]
    assert pg.fetch(app, "SELECT count(*) AS n FROM agents")[0]["n"] == 0
    assert pg.fetch(app, "SELECT name FROM agents WHERE id = $1::text::uuid", g["id"], org=org)[0]["name"] == "Yedeklenen"
    keys = [r["object_key"] for r in sql("SELECT object_key FROM documents")]
    assert keys and all((tmp_path / "f" / k).is_file() for k in keys)
    # geri yüklenen sistem migration açısından günceldir
    r = subprocess.run(["python", "-m", "ailon.core.migrate"], cwd=ROOT / "services/api", env={**ENV, "ADMIN_DATABASE_URL": f"{ADMIN}/{target}", "DATABASE_URL": app}, capture_output=True, text=True, check=True)
    assert "up to date" in r.stdout
    with open(Path(out) / "db.dump", "r+b") as f:
        f.seek(100)
        f.write(b"bozuk")
    r = subprocess.run([ROOT / "deploy/restore.sh", out, "--yes"], env=env, capture_output=True, text=True)
    assert r.returncode == 1 and "damaged" in r.stderr
    pg.run(f"{ADMIN}/postgres", f"DROP DATABASE {target} WITH (FORCE)")


@pytest.mark.skipif(not shutil.which("docker") or subprocess.run(["docker", "info"], capture_output=True).returncode != 0, reason="docker yok")
def test_ac14_airgap_bundle(tmp_path):
    """Paketleme → doğrulama → yükleme. Gerçek imajlar yerine küçük yerel imaj kullanılır; mekanizma aynıdır."""
    image = "ailon-airgap-test:1"
    (tmp_path / "root").mkdir()
    (tmp_path / "root" / "x").write_text("ok")
    tar = subprocess.run(["tar", "-C", str(tmp_path / "root"), "-c", "x"], capture_output=True, check=True).stdout
    subprocess.run(["docker", "import", "-", image], input=tar, check=True, capture_output=True)
    key, pub, out = tmp_path / "k.pem", tmp_path / "p.pem", tmp_path / "paket"
    subprocess.run(["openssl", "genrsa", "-out", key, "2048"], check=True, capture_output=True)
    subprocess.run(["openssl", "rsa", "-in", key, "-pubout", "-out", pub], check=True, capture_output=True)
    subprocess.run([ROOT / "infrastructure/airgap/bundle.sh", out], env={**os.environ, "IMAGES": image, "SIGNING_KEY": str(key)}, check=True, capture_output=True)
    subprocess.run(["docker", "rmi", image], check=True, capture_output=True)
    env = {**os.environ, "PUBLIC_KEY": str(pub)}
    subprocess.run([out / "load.sh", tmp_path / "hedef"], env=env, check=True, capture_output=True)
    assert subprocess.run(["docker", "image", "inspect", image], capture_output=True).returncode == 0
    assert (tmp_path / "hedef/docker-compose.yml").is_file() and (tmp_path / "hedef/deploy/install.sh").is_file()
    with open(out / "ailon.tar", "ab") as f:
        f.write(b"x")
    r = subprocess.run([out / "load.sh", tmp_path / "hedef2"], env=env, capture_output=True, text=True)
    assert r.returncode == 1 and "has been changed" in r.stderr
    subprocess.run(["docker", "rmi", image], capture_output=True)


def test_openapi_covers_contract(stack):
    """Şartnamedeki her uç nokta uygulanmış ve yayımlanan OpenAPI güncel."""
    live = httpx.get(BASE + "/openapi.json", trust_env=False).json()
    spec = yaml.safe_load((ROOT / "docs/spec/AILON-API/openapi.yaml").read_text())

    def norm(p):
        import re
        return re.sub(r"\{\w+\}", "{}", p.removeprefix("/api/v1"))
    have = {(norm(p), m) for p, ms in live["paths"].items() for m in ms}
    missing = [(p, m) for p, ms in spec["paths"].items() for m in ms if m in ("get", "post", "patch", "put", "delete") and (norm(p), m) not in have]
    assert not missing, missing
    assert json.loads((ROOT / "docs/api/openapi.json").read_text()) == live, "make openapi çalıştırın"


def test_python_sdk(wa):
    import sys
    sys.path.insert(0, str(ROOT / "packages/python-sdk"))
    from ailon_sdk import Ailon, AilonError
    k = wa.c("POST", "/api-keys", json={"name": "sdk", "project_id": wa.pid, "permissions": ["read", "agents:write", "agents:deploy", "tools:execute", "conversations:read"]})["key"]
    c = Ailon(f"http://localhost:{API}", api_key=k)
    a = c.agents.create(wa.pid, name="SDK agent'ı", instructions="Yardımcı ol.", model_config=wa.model("ailon-demo"))
    c.agents.deploy(a["id"], version=1)
    text = "".join(e["data"]["text"] for e in c.agents.stream(a["id"], "merhaba") if e["event"] == "message.delta")
    assert text.startswith("Merhaba")
    r = c.agents.run(a["id"], "merhaba", idempotency_key="sdk-1")
    assert r["status"] == "completed" and c.agents.run(a["id"], "merhaba", idempotency_key="sdk-1")["id"] == r["id"]
    try:
        c.get("/api-keys")
        raise AssertionError
    except AilonError as e:
        assert e.code == "PERMISSION_DENIED" and e.request_id
