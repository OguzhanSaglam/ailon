# Kurulum

[English](INSTALL.md) | **Türkçe**

## Tek sunucu (Docker Compose)

```bash
./deploy/install.sh --lang tr --domain ailon.kurum.com --org "Kurum Adı" --email yonetici@kurum.com
```

| Durum | Seçenek |
|---|---|
| İnternete açık alan adı | Seçenek vermeyin; Let's Encrypt sertifikası otomatik alınır (80 ve 443 açık olmalı) |
| Kurumun kendi sertifikası | `deploy/certs/tls.crt` ve `tls.key` koyup `--tls certs` |
| Varsayılan mesaj dili | `--lang tr` veya `--lang en` (`.env` içinde `DEFAULT_LANGUAGE`; her kurum kendi dilini Ayarlar'dan seçer) |
| Kapalı ağ, deneme | `--tls internal` (Caddy kendi CA'sını üretir; tarayıcıya tanıtmanız gerekir) |

Betik tekrar çalıştırılabilir; mevcut `.env` ve veriler korunur. **`.env` dosyasını güvenli bir yere yedekleyin:** `MASTER_KEY` kaybolursa kasadaki secret'lar bir daha açılamaz.

Dışarıya yalnızca 80 ve 443 açılır. Veritabanı, Redis, NATS ve MinIO dış ağa çıkışı olmayan bir ağdadır.

### Model bağlama

Konsol → Modeller → Model bağla.

| Servis | Adres | Not |
|---|---|---|
| vLLM | `http://sunucu:8000` | Tool kullanımı için `--enable-auto-tool-choice --tool-call-parser <model>` ile başlatın |
| Ollama | `http://host.docker.internal:11434` (aynı sunucu) | `OLLAMA_HOST=0.0.0.0`; tool destekleyen bir model seçin |
| llama.cpp | `http://sunucu:8080` | `--jinja` ile başlatın |
| OpenAI uyumlu | `https://.../v1` | API anahtarı şifreli kasada saklanır |

### Kurum içi sistemlere tool

Tool'lar varsayılan olarak kurum içi adreslere erişemez. Erişilecek host'ları `.env` içinde açıkça yazın ve `docker compose up -d` çalıştırın:

```
INTERNAL_TOOL_HOSTS=erp.kurum.local,10.0.4.12:8080
```

Kurum dışı adresler için hem tool'da hem agent politikasında dış ağ izni gerekir.

### SSO (Keycloak / OIDC)

Hazır Keycloak ile: `docker compose --profile sso up -d`, `.env` içindeki `OIDC_ISSUER` ve `OIDC_INTERNAL_ISSUER` satırlarını açın, `docker compose up -d`. Yönetim ekranı `https://alan-adı/auth`; SAML sağlayıcıları ve MFA Keycloak'ta tanımlanır.

Mevcut OIDC sağlayıcınız için `OIDC_ISSUER`, `OIDC_CLIENT_ID`, `OIDC_CLIENT_SECRET` verin; dönüş adresi `https://alan-adı/api/v1/auth/sso/callback`. Kullanıcı önce AILON'da tanımlı olmalıdır (e-posta ile eşleşir). Herkesi izleyici olarak almak için `OIDC_AUTO_PROVISION_ORG=<kurum kısa adı>`.

### İzleme

`docker compose --profile observability up -d` ve `.env` içinde `OTEL_EXPORTER_OTLP_ENDPOINT`, `PROMETHEUS_URL`. Grafana yalnızca sunucunun kendisinden açılır: `127.0.0.1:3001` (SSH tüneli kullanın).

## Kubernetes (Helm)

PostgreSQL (pgvector), Redis, NATS ve S3 uyumlu depo kümede hazır olmalıdır; chart bunları kurmaz.

```bash
kubectl create namespace ailon-system
kubectl -n ailon-system create secret generic ailon-secrets \
  --from-literal=JWT_SECRET=$(openssl rand -hex 32) --from-literal=MASTER_KEY=$(openssl rand -hex 32) \
  --from-literal=ADMIN_DATABASE_URL=postgresql://ailon:...@pg:5432/ailon \
  --from-literal=DATABASE_URL=postgresql://ailon_app:...@pg:5432/ailon \
  --from-literal=REDIS_URL=... --from-literal=NATS_URL=... --from-literal=S3_ACCESS_KEY=... --from-literal=S3_SECRET_KEY=...
helm upgrade --install ailon infrastructure/helm/ailon -n ailon-system --set domain=ailon.kurum.com
kubectl -n ailon-system exec deploy/ailon-api -- env ADMIN_DATABASE_URL=... AILON_ADMIN_PASSWORD=... \
  python -m ailon.seed bootstrap --org "Kurum" --slug kurum --email yonetici@kurum.com
```

`ADMIN_DATABASE_URL` yalnızca migration işine verilir; `pgcrypto` ve `vector` eklentilerini kurabilen, rol oluşturabilen bir kullanıcı olmalıdır.

## İnternetsiz kurulum

İnternete bağlı makinede `./infrastructure/airgap/bundle.sh` paketi üretir (imajlar, dosyalar, bağımlılık listeleri, SHA-256 listesi; `SIGNING_KEY` verilirse imza). Hedef sunucuda:

```bash
PUBLIC_KEY=release.pem ./load.sh /opt/ailon
cd /opt/ailon && ./deploy/install.sh --lang tr --no-build --tls internal --domain ailon.kurum.local --org "Kurum" --email ...
```

Telegram gibi dış kanallar internetsiz ortamda çalışmaz.
