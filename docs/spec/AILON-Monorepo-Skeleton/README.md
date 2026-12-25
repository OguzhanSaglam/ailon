# AILON — Monorepo İskeleti

Modüler monorepo yapısı. Kurumsal özellikler tek repository içinde karışık değil; modüller net sınırlarla ayrılır ve ileride bağımsız servislere çıkarılabilir.

## Dizin ağacı

```
ailon/
├── apps/
│   ├── web-console/          # Next.js yönetim paneli
│   ├── web-widget/           # Website embed widget
│   └── docs/                 # Dokümantasyon sitesi
├── services/
│   ├── api-gateway/
│   ├── identity/
│   ├── organization/
│   ├── agent-management/
│   ├── agent-runtime/
│   ├── model-router/
│   ├── channel-gateway/
│   ├── tool-service/
│   ├── conversation/
│   ├── memory/
│   ├── knowledge/
│   ├── workflow/
│   ├── governance/
│   ├── evaluation/
│   └── observability/
├── packages/
│   ├── python-sdk/
│   ├── typescript-sdk/
│   ├── agent-schema/         # JSON Schema (bkz. AILON-Schemas)
│   ├── workflow-schema/
│   ├── channel-contracts/
│   ├── model-adapters/       # openai-compatible, vllm, ollama, llama-cpp
│   └── tool-sdk/
├── adapters/
│   ├── openai-compatible/
│   ├── vllm/
│   ├── ollama/
│   ├── llama-cpp/
│   ├── telegram/
│   ├── whatsapp/
│   └── mcp/
├── infrastructure/
│   ├── docker/
│   ├── helm/
│   ├── kubernetes/
│   ├── monitoring/
│   └── airgap/
├── database/
│   ├── migrations/
│   ├── seeds/
│   └── schemas/
├── tests/
│   ├── unit/
│   ├── integration/
│   ├── security/
│   ├── performance/
│   └── e2e/
├── docs/
│   ├── architecture/
│   ├── api/
│   ├── deployment/
│   ├── security/
│   └── development/
├── .github/workflows/
├── docker-compose.yml
├── Makefile
├── LICENSE
└── README.md
```

## Repository prensipleri

- API sözleşmeleri OpenAPI ile versiyonlanır.
- Agent ve workflow tanımları JSON Schema ile doğrulanır.
- Her modülün kendi testleri vardır.
- Migration olmadan production veritabanı şeması değişmez.
- Secret ve müşteri verileri hiçbir zaman Git'e girmez.
- Docker image'ları ve release paketleri imzalanır.
- Kurulum dokümantasyonu geliştirme dokümantasyonundan ayrı tutulur.

## Başlangıç adımları

```bash
make bootstrap        # bağımlılıkları kur, pre-commit hook'larını etkinleştir
make dev              # docker compose ile tüm yığını kaldır
make migrate          # PostgreSQL migration'larını uygula
make test             # unit + integration testleri
make demo-seed        # IT Service Desk demo verisini yükle
```
