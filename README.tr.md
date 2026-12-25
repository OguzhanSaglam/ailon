# AILON

[English](README.md) | **Türkçe**

Kurumların AI agent'larını kendi altyapılarında tasarladığı, çalıştırdığı, kanallara dağıttığı, yetkilendirdiği ve izlediği self-hosted platform.

![Genel bakış](docs/images/genel-bakis.png)

## Production kurulumu

Gerekenler: Docker Engine 24+ ve Compose v2 olan bir Linux sunucu (en az 4 çekirdek, 8 GB RAM), sunucuya yönlenen bir alan adı ve erişebildiği bir dil modeli servisi.

```bash
./deploy/install.sh --lang tr --domain ailon.kurum.com --org "Kurum Adı" --email yonetici@kurum.com
```

Betik gizli anahtarları üretir (`.env`), imajları derler, veritabanını hazırlar, TLS sertifikasını alır ve yönetici parolasını bir kez gösterir. İlk girişte konsol sizi adım adım yönlendirir: model bağla → doküman yükle → agent oluştur → test et ve yayınla → kanala bağla.

Kurum içi sertifika, SSO, izleme, yedekleme, güncelleme ve Kubernetes: [docs/KURULUM.md](docs/KURULUM.md). Günlük işletim: [docs/ISLETIM.md](docs/ISLETIM.md).

**Model:** AILON kendi modelini getirmez. vLLM, Ollama, llama.cpp server veya OpenAI uyumlu herhangi bir servis bağlanır.

## Neler var

| | |
|---|---|
| Agent'lar | Şablon, değişmez sürüm + fark görünümü, deneme alanı, rolling/canary yayın, geri alma, import/export |
| Tool'lar | HTTP API, MCP ve yerleşik tool'lar; her çağrıda izin listesi → yetki → onay → şema → dış ağ → hız sınırı |
| İnsan onayı | Parametre checksum'lı onay; karar gelene kadar çalışma kalıcı olarak bekler |
| Workflow | Görsel editör: agent, model, tool, hafıza, koşul, paralel, onay, webhook, hata yakalama; cron ve olay tetikleyici, adım adım hata ayıklama |
| Bilgi ve hafıza | PDF/DOCX/XLSX/CSV/TXT/MD/HTML işleme, hibrit arama, kaynak gösterme, kullanıcıya bağlı hafıza |
| Kanallar | Web widget, Telegram, REST API, WebSocket; tek gelen kutusu ve temsilciye devir |
| Gözlem | Adım adım trace, metrik, alarm, OpenTelemetry ve Prometheus çıkışı |
| Değerlendirme | Test setleri, sürüm karşılaştırma, düşük başarıda yayını engelleme |
| Güvenlik | PostgreSQL RLS ile tenant izolasyonu, RBAC, SSO (OIDC), şifreli secret kasası veya Vault, değiştirilemez denetim kaydı, PII maskeleme |

Konsol ve sunucu Türkçe ve İngilizce çalışır. Hata mesajları konsolda seçtiğiniz dilde gelir; alarmlar, bildirimler ve platformun son kullanıcıya yazdığı mesajlar kurumun Ayarlar'daki dilini izler.

Şartnameye göre durum ve bilinen sınırlar: [docs/DURUM.md](docs/DURUM.md).

## Yapı

```
services/api        FastAPI control plane + worker'lar (ailon/modules, ailon/runtime, ailon/workers)
services/mock-llm   Yalnızca test ve demo için sahte model
apps/web-console    Next.js konsol        apps/web-widget   Siteye eklenen sohbet penceresi
packages            Python SDK, TypeScript SDK, JSON Schema'lar
database            Migration'lar ve demo dokümanları
deploy              Kurulum, yedekleme, geri yükleme, TLS     infrastructure   Helm, izleme, Keycloak, air-gap
tests               unit, integration, security, e2e, performance
docs/spec           Orijinal PRD ve şartname paketi
```

## Geliştirme

PostgreSQL 16 + pgvector, Redis 7 ve NATS 2.10 yerelde çalışırken:

```bash
make bootstrap && make migrate && make dev     # API :8000
AILON_ADMIN_PASSWORD=en-az-12-karakter make demo-seed
make console                                   # konsol :3000
make test                                      # gerçek PG/Redis üzerinde, ayrı süreçlerle
```

Demo modu (`DEMO_MODE=true`) örnek sunucu, müşteri ve sipariş tool'larını açar; `ENV=production` iken başlatılamaz.
