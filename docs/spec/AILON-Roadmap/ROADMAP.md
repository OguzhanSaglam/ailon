# AILON — Geliştirme Roadmap'i

Takvim, küçük ve deneyimli bir geliştirme ekibi varsayımıyla kaba planlamadır. Tek geliştiriciyle veya kapsam genişledikçe süre uzayacaktır. Fazlar kısmen paralel ilerleyebilir.

## Phase 1 — Core Platform (4–6 hafta)

Organizasyon, proje, kullanıcı, agent, model router, runtime, temel API ve dashboard.

- Organization/Project/User yönetimi + OIDC hazır altyapı (Keycloak)
- Agent CRUD + immutable sürümleme + temel Agent Studio ekranları
- Model Router: ilk OpenAI-compatible provider adapter'ı
- Agent Runtime: basit execution, SSE streaming
- Observability temeli: request ID + OpenTelemetry
- Monorepo kurulumu (FastAPI + Next.js), PostgreSQL migration'ları

**Çıkış kriteri:** Panelden agent oluşturulabilir, model bağlanabilir, test mesajı gönderilebilir, execution sonucu görülebilir.

## Phase 2 — Channels & Tools (4–6 hafta)

Web widget, Telegram, REST API, tool hub, conversation inbox ve human handoff.

- Website widget (embed, tema, oturum) + Telegram adapter (P0)
- Ortak ChannelMessage sözleşmesi + channel worker
- Tool Hub: registry, JSON Schema doğrulama, timeout/retry/idempotency, vault
- Unified Inbox: arama/filtre, atama, human handoff, özet
- Agent deployment (rolling) + temel rollback

## Phase 3 — Intelligence (5–8 hafta)

Memory, knowledge ingestion, RAG, workflow builder ve multi-agent orchestration.

- Knowledge ingestion hattı: Upload → Parse → Normalize → Chunk → Embed → Index → Retrieve → Rerank
- Memory Service: 7 hafıza türü, access policy, expiration
- Görsel Workflow Builder (node palette, canvas, debug, step execution)
- Orchestration modları: supervisor/worker, sequential, parallel, conditional, event-driven, scheduled
- WhatsApp (Business API), WebSocket, Mobile SDK (P1)

## Phase 4 — Operations & Governance (4–6 hafta)

Trace explorer, metrics, evaluation, audit, approval, SSO ve policy engine.

- Trace Explorer: span ağacı, latency waterfall, maskeleme
- Evaluation: dataset, regresyon testleri, model karşılaştırma, injection testleri
- Governance: policy engine, human approval akışı, audit log
- SSO/SAML tam entegrasyon, MFA
- Dashboard rol bazlı farklılaşma; alarm yönetimi

## Phase 5 — Enterprise Production (4–8 hafta)

On-prem Helm deployment, HA, air-gap, backup, disaster recovery, hardening ve load testing.

- Helm chart olgunlaştırma, HA profiller, autoscaling
- Air-gap kurulum paketi (mirror, offline lisans, SBOM/imza)
- Backup/restore + DR tatbikatı (RPO 15 dk / RTO 2 saat tasarım hedefi)
- Load test: 1.000 eşzamanlı execution hedefi, kapasite benchmark'ları
- Güvenlik hardening + penetrasyon testi hazırlığı
- Teams/Slack/E-mail kanalları, template marketplace (P2)

## Faz bağımlılıkları

```
Phase 1 ──► Phase 2 ──► Phase 3
   │            │           │
   └────► Phase 4 ◄────────┘
              │
              ▼
           Phase 5
```

Phase 4'ün bir kısmı (observability temeli, audit) Phase 1'den itibaren kademeli ilerler. Phase 5, önceki fazların çıktılarını üretim standardına çıkarır.
