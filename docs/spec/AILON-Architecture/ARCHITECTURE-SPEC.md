# AILON — Architecture Specification

Bu doküman servis sınırlarını, execution yaşam döngüsünü, event sözleşmelerini, hata yönetimini ve güvenlik mimarisini kilitler. Servis sınırları yanlış belirlenirse düzeltme maliyeti ekran tasarımından çok daha yüksektir; bu yüzden geliştirme öncesi bu şartname esas alınır.

## 1. Mimari genel bakış

AILON iki düzlemden oluşur:

- **Control Plane** — yönetim: kimlik, organizasyon/proje, agent tanımları ve sürümleri, kanal bağlantıları, tool registry, policy/approval, audit. Kullanıcı hatası veya yavaşlama execution'ı etkilememeli.
- **Execution Plane** — çalışma: agent runtime, orchestrator, model router, tool worker'ları, channel worker'ları. Yatay ölçeklenir, kuyruk tabanlıdır, uzun süreli state tutabilir.

```
CLIENT & CHANNEL LAYER
Admin UI · Widget · WhatsApp · Telegram · SDK · API
        │
API GATEWAY  (Auth · Tenant Resolution · Rate Limit · Routing)
        │
CONTROL PLANE
Identity · Organization · Agent Mgmt · Channel Mgmt · Tool Registry
Conversation · Memory/Knowledge · Workflow Mgmt · Governance · Evaluation
        │
EXECUTION PLANE
Agent Runtime · Orchestrator · Model Router · Tool Workers · Channel Workers
        │
DATA PLANE
PostgreSQL(+pgvector) · Redis · NATS · MinIO/S3 · OTel Backend
```

Bkz. `diagrams/high-level-architecture.mmd` (PNG: `high-level-architecture.png`).

## 2. Servis sınırları ve sorumluluklar

| Servis | Sorumluluk | Öncelik | Veri sahipliği (modül tabloları) |
|---|---|---|---|
| API Gateway | İstek yönlendirme, kimlik doğrulama, tenant çözümleme, rate limit | P0 | — (stateless) |
| Identity Service | Kullanıcı, rol, SSO (Keycloak/OIDC) | P0 | `users`, `roles`, `user_roles` |
| Organization Service | Organizasyon, proje, tenant bağlamı | P0 | `organizations`, `projects` |
| Agent Service | Agent tanımları, sürümler, deployment | P0 | `agents`, `agent_versions`, `deployments` |
| Model Router | Provider katalog, routing, fallback, maliyet | P0 | `model_providers`, `model_catalog` |
| Agent Runtime | Agent execution, LLM döngüsü, streaming | P0 | `agent_runs` |
| Channel Gateway | Mesaj alma/gönderme, adapter yaşam döngüsü | P0 | `channels` |
| Tool Service | Tool registry + execution, policy kontrolü | P0 | `tools`, `tool_executions` |
| Conversation Service | Konuşma, mesaj, atama, handoff | P0 | `conversations`, `messages` |
| Memory Service | Hafıza kayıtları, retrieval | P1 | `memory_records`, `embeddings` |
| Knowledge Service | Doküman ingestion, chunk, index | P1 | `knowledge_bases`, `documents`, `chunks` |
| Workflow Service | Workflow tanımı + run orkestrasyonu | P1 | `workflows`, `workflow_runs`, `workflow_node_runs` |
| Governance Service | Policy engine, approval, audit | P1 | `approvals`, `audit_logs`, `policies` |
| Evaluation Service | Dataset, test koşumu, skorlama | P1 | `evaluations`, `evaluation_results` |
| Observability Service | Trace/metric/log toplama ve sunma | P0 | OTel backend (Tempo/Loki/Prometheus) |
| Notification Service | Alarm ve bildirim dağıtımı | P1 | `notifications` |
| Infrastructure Service | Model/GPU sağlık bilgisi | P2 | — (Prometheus sorgular) |
| Billing/Usage Service | Kullanım ve maliyet kaydı | P2 | `usage_events` |

### 2.1 Modüler monolith → servis ayrımı stratejisi

İlk sürümde 17 ayrı Kubernetes deployment **yok**. Başlangıç topolojisi:

- Modüler FastAPI backend (control plane modülleri tek süreç, net modül sınırları)
- Ayrı **agent worker** (execution plane)
- Ayrı **channel worker**
- Ayrı **document processing worker**
- Ayrı **observability collector** (OTel Collector)

Modül sınırları veri sahipliğiyle hizalıdır; yoğunluk arttığında modül, kendi tablolarıyla birlikte bağımsız servise çıkarılır. Çapraz modül çağrıları doğrudan tablo JOIN'i yerine servis içi arayüz (interface) üzerinden yapılır.

## 3. Agent execution yaşam döngüsü

```
Incoming Message
 → Channel Gateway (adapter → ChannelMessage normalize)
 → Identity & Tenant Resolution
 → Conversation Service (conversation bul/oluştur, mesajı kaydet)
 → Agent Resolver (kanala bağlı agent + aktif sürüm)
 → Policy Evaluation (agent policy profili)
 → Agent Runtime (run_id oluştur)
     → Memory Retrieval (varsa)
     → Model Router → LLM Inference
     → Tool Call? → Tool Gateway → Permission Check → Tool Execution → (döngü)
     → Response Validation (PII, format, policy)
 → Channel Adapter → Kullanıcı
 → Trace & Metrics (her adımda span)
```

Her execution için `run_id` üretilir ve conversation, workflow, model çağrıları, tool çağrıları ve trace kayıtları boyunca taşınır. Bkz. `diagrams/agent-execution-flow.mmd`.

### 3.1 Runtime izolasyonu

- Kullanıcı kodu ayrı container/sandbox içinde; CPU/memory limiti, süre limiti, eşzamanlılık limiti.
- Network egress policy ile sınırlı; dosya sistemi izole; secret erişimi izinli kanalla.
- Tool çağrısı ile arbitrary code execution **ayrı** kavramlardır; karıştırılmaz.

### 3.2 Workflow yaşam döngüsü

`Created → Queued → Running → Waiting → Completed / Failed / Cancelled / Timed Out`

Her node ayrı execution kaydı oluşturur. Workflow resumable olmalı: onay veya harici olay beklerken süreç restart edilse bile state kalıcıdır, baştan çalıştırma gerekmez.

### 3.3 Model routing ve fallback

- Provider adapter'ları OpenAI-compatible sözleşmeyi temel alır (vLLM, Ollama, llama.cpp, bulut provider'lar).
- Agent tanımında birincil model + fallback politikası (policy'deki alternatif model) bulunur.
- Routing kararları: tenant/project policy, maliyet katsayısı, sağlık durumu (circuit breaker), veri-egress kısıtı.
- Maliyet: provider fiyatı veya kurumun dahili katsayısı; yerel modelde sıfır varsayılmaz.

## 4. Event sözleşmeleri (NATS)

Konular (subject) deseni: `ailon.<domain>.<entity>.<event>`

| Subject | Üreten | Tüketen | Açıklama |
|---|---|---|---|
| `ailon.agent.run.created` | Runtime | Observability, Usage | Run başladı |
| `ailon.agent.run.completed` | Runtime | Conversation, Evaluation, Webhook dispatcher | Run bitti (başarı/hata) |
| `ailon.agent.run.failed` | Runtime | Alerts, Notification | Run hata ile bitti |
| `ailon.tool.execution.completed` | Tool Service | Observability | Tool çağrısı sonucu |
| `ailon.conversation.message.received` | Channel GW | Conversation, Runtime trigger | Yeni kullanıcı mesajı |
| `ailon.approval.requested` | Governance | Notification, UI realtime | Onay bekliyor |
| `ailon.approval.decided` | Governance | Runtime (resume), Audit | Onay/red kararı |
| `ailon.workflow.run.state_changed` | Workflow | Observability, Notification | Workflow durum değişimi |
| `ailon.knowledge.document.processed` | Knowledge worker | Memory/Knowledge | Doküman indexlendi |
| `ailon.alert.fired` | Observability | Notification | Alarm tetiklendi |

Event zarfı (envelope):

```json
{
  "id": "evt_01J...",
  "type": "agent.run.completed",
  "created_at": "2026-12-25T10:00:00Z",
  "organization_id": "org_...",
  "project_id": "prj_...",
  "trace_id": "trc_...",
  "data": { }
}
```

Kurallar: at-least-once teslim, tüketici idempotent olmalı, `id` ile deduplication, schema değişimi geriye uyumlu (additive) olmalı.

## 5. Hata yönetimi

- Standart hata formatı: `{ "error": { "code", "message", "request_id", "details" } }` (bkz. API spec).
- Hata kodları: `AUTHENTICATION_FAILED`, `PERMISSION_DENIED`, `TENANT_ACCESS_DENIED`, `AGENT_NOT_FOUND`, `AGENT_NOT_DEPLOYED`, `MODEL_UNAVAILABLE`, `TOOL_EXECUTION_FAILED`, `APPROVAL_REQUIRED`, `RATE_LIMIT_EXCEEDED`, `EXECUTION_TIMEOUT`, `QUOTA_EXCEEDED`, `VALIDATION_ERROR`.
- Retry politikası: tool bazında `retry_count` + üstel backoff + jitter; idempotency key ile tekrar koruması.
- Circuit breaker: model provider ve tool'larda; açık devre durumunda fallback/alternatif.
- Timeout katmanları: agent execution (örn. 60 sn), LLM çağrısı, tool çağrısı (örn. 10 sn) ayrı ayrı tanımlanır.

## 6. Güvenlik mimarisi (özet)

Detay: `../AILON-Security/SECURITY-ARCHITECTURE.md`

- Kimlik: OIDC/SAML + MFA (Keycloak); API için OAuth2/JWT veya API key.
- Yetkilendirme: RBAC + kaynak bazlı ince izin; her tool çağrısında backend policy kontrolü.
- Tenant izolasyonu: uygulama scope + PostgreSQL RLS + cache key'de tenant + vector metadata filtresi + storage prefix.
- Secret: Vault entegrasyonu; DB'de yalnızca `secret_reference`.
- Egress kontrolü ve network policy; prompt injection savunmaları; PII redaction; değiştirilemez audit.
- LLM girdisi güvenilmez kabul edilir: tool parametreleri JSON Schema ile doğrulanır, doğrudan shell/SQL yapılmaz.

## 7. Observability

Her işlem trace/span ilişkisiyle kaydedilir (OpenTelemetry). İzlenen nesneler: Agent Run, Workflow Run, LLM Call, Tool Call, Memory Retrieval, RAG Retrieval, Channel Delivery, Model Server, Infrastructure.

Dashboard metrik kategorileri: Agent, LLM, Tool, Memory, Workflow, Channel, Infrastructure (CPU/RAM/GPU/VRAM), Business (resolution, handoff, satisfaction).

## 8. Veri mimarisi (özet)

PostgreSQL ana DB; pgvector başlangıç embedding katmanı; Redis cache/session; NATS event/execution mesajları; MinIO dosya/medya; OTel backend trace/log. Detay ve DDL: `../AILON-Database/`.

## 9. Deployment profilleri

Development (tek node) · Pilot (küçük K8s) · Production (HA) · Air-gapped (internetsiz). Namespace tasarımı ve Helm: `../AILON-Deployment/`.
