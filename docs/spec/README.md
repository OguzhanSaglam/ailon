# AILON — Enterprise Agentic AI Platform

**Paket içeriği:** PRD, teknik mimari şartname, veritabanı tasarımı, API sözleşmeleri, JSON Schema'lar, güvenlik politikaları, on-premise deployment dosyaları (Docker Compose + Helm + Kubernetes), geliştirme roadmap'i ve sprint planları, UI/UX konsept ekranları, test/kabul kriterleri ve demo senaryosu.

> **Konumlandırma:** One Control Plane. Multiple Agents. Multiple Models. Multiple Channels. Full Observability.
> AILON, kurumların AI agent'larını kendi veri merkezlerinde (on-premise) tasarlaması, çalıştırması, kanallara dağıtması, yetkilendirmesi ve izlemesi için self-hosted bir Agentic AI işletim platformudur.

---

## Paket yapısı

| Klasör | İçerik |
|---|---|
| `AILON-PRD/` | Orijinal ürün gereksinim dokümanı (PRD) + özet ve karar kayıtları |
| `AILON-Architecture/` | Mimari şartname, servis sınırları, sequence/flow diyagramları (kaynak + PNG) |
| `AILON-Database/` | Tam PostgreSQL DDL, indeksler, RLS politikaları, migration sırası, ER diyagramı |
| `AILON-API/` | OpenAPI 3.1 şartnamesi, webhook/event sözleşmeleri, hata kodları |
| `AILON-Schemas/` | Agent, workflow, tool, channel, policy için JSON Schema dosyaları |
| `AILON-Security/` | Güvenlik mimarisi, RBAC matrisi, agent policy profilleri, approval akışı |
| `AILON-Deployment/` | docker-compose, Helm chart iskeleti, Kubernetes namespace yapısı, air-gap ve backup runbook'ları |
| `AILON-Roadmap/` | 5 fazlı roadmap, sprint planı, backlog (CSV), kaynak/takvim tahminleri |
| `AILON-UI-UX/` | Ekran konseptleri (HTML mockup'lar), navigasyon ve tasarım sistemi notları |
| `AILON-Testing/` | Kabul kriterleri (AC-01…AC-14), kritik güvenlik test senaryoları, CI kontrolleri |
| `AILON-Demo/` | İlk gerçek kullanım senaryosu: Kurumsal IT Service Desk agent'ı |
| `AILON-Monorepo-Skeleton/` | Başlangıç repo iskeleti (dizin ağacı, Makefile, CI şablonu) |

## Kesinleşen teknik kararlar

| Alan | Tercih |
|---|---|
| Frontend | Next.js + TypeScript |
| Backend | Python + FastAPI (modüler monolith → servis ayrımı) |
| Database | PostgreSQL + pgvector |
| Cache / Session | Redis |
| Messaging | NATS |
| Object Storage | MinIO (S3 uyumlu) |
| Agent Runtime | Adapter tabanlı, LangGraph destekli |
| Workflow | AILON kendi workflow schema'sı |
| Observability | OpenTelemetry + Prometheus + Grafana, Loki, Tempo |
| Authentication | Keycloak / OIDC (+ SAML) |
| Deployment | Docker + Kubernetes + Helm |
| API | REST + SSE + WebSocket, `/api/v1` |
| SDK | Python + TypeScript |

## Geliştirme fazları (özet)

| Faz | Kapsam | Tahmini süre |
|---|---|---|
| 1 — Core Platform | Org, proje, kullanıcı, agent, model router, runtime, temel API, dashboard | 4–6 hafta |
| 2 — Channels & Tools | Web widget, Telegram, REST API, tool hub, unified inbox, human handoff | 4–6 hafta |
| 3 — Intelligence | Memory, knowledge ingestion, RAG, workflow builder, multi-agent | 5–8 hafta |
| 4 — Operations & Governance | Trace explorer, metrics, evaluation, audit, approval, SSO, policy engine | 4–6 hafta |
| 5 — Enterprise Production | On-prem Helm, HA, air-gap, backup/DR, hardening, load test | 4–8 hafta |

Detaylar: `AILON-Roadmap/`

## Nasıl başlanır?

1. `AILON-PRD/PRD-summary.md` — ürün özeti ve kararlar
2. `AILON-Architecture/ARCHITECTURE-SPEC.md` — servis sınırları ve akışlar
3. `AILON-Database/schema.sql` — veritabanını ayağa kaldırın
4. `AILON-API/openapi.yaml` — API sözleşmesini inceleyin
5. `AILON-Deployment/docker-compose.yml` — yerel ortamı başlatın
6. `AILON-Roadmap/sprint-plan.md` — ilk sprint ile başlayın

## Temel mimari ilkeler

- **Control Plane / Execution Plane ayrımı:** Yönetim hatası agent çalışmasını etkilememeli.
- **Tek tanım modeli:** No-code builder ve code-first SDK aynı agent/workflow tanımına dönüşür.
- **Model agnostic:** Provider değişimi ürünün veri modelini ve UI'ını değiştirmez.
- **Güvenlik prompt'ta değil backend'de:** Yetkilendirme her tool çağrısında uygulanır.
- **Tenant izolasyonu çift katmanlı:** Uygulama scope + PostgreSQL RLS.
- **Tam gözlemlenebilirlik:** Her execution bir trace ile ilişkilendirilir.
