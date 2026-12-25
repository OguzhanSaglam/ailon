# AILON — PRD Özeti ve Karar Kayıtları

Kaynak dokümanın tamamı: `PRD-original.txt`

## 1. Ürün kimliği

| Karar | Değer |
|---|---|
| Ürün adı | AILON |
| Kategori | Enterprise Agentic AI Operations Platform |
| Hedef müşteri | Enterprise |
| Deployment | On-premise (Kubernetes / Docker) |
| Agent geliştirme | No-code + Code-first + API |
| Model yaklaşımı | Model agnostic |
| Ana arayüz | Web tabanlı yönetim paneli (Enterprise Control Center) |

**Tanım:** AILON, kurumların AI agent'larını tasarlaması, çalıştırması, farklı iletişim kanallarına dağıtması, kurumsal verilerle ilişkilendirmesi, yetkilendirmesi ve performansını izlemesi için geliştirilen self-hosted platformdur.

**Motto:** One Control Plane. Multiple Agents. Multiple Models. Multiple Channels. Full Observability.

## 2. Hedefler (G-01 … G-10)

| ID | Hedef | Başarı kriteri |
|---|---|---|
| G-01 | Agent lifecycle yönetimi | Oluşturma, test, yayınlama, rollback |
| G-02 | Çok kanallı iletişim | Tek agent'ın birden fazla kanalda çalışması |
| G-03 | Model bağımsızlığı | Birden fazla inference sağlayıcısına bağlanma |
| G-04 | Multi-agent orchestration | Agent'ların görev paylaşımı |
| G-05 | Kurumsal hafıza | Yetkili bilgi kaynaklarını kullanma |
| G-06 | Observability | Her agent çalışmasının izlenebilirliği |
| G-07 | Governance | Yetki, onay, audit kontrolleri |
| G-08 | On-prem deployment | İnternetsiz/kısıtlı ağda çalışabilme |
| G-09 | Geliştirici deneyimi | SDK, API, webhook, custom tool |
| G-10 | Operasyon yönetimi | Sağlık, kapasite, hata, maliyet |

## 3. Kapsam dışı (ilk sürüm)

- Kendi temel LLM eğitimi, kendi GPU inference motoru.
- WhatsApp/Telegram mesajlaşma altyapısının yeniden inşası.
- Her ERP/CRM için özel entegrasyon; tam CRM/ERP ürünü olmak.
- Agent'ların izinsiz kendi kod/yetkilerini değiştirmesi.

AILON = entegrasyon + orkestrasyon + kontrol + yönetim + gözlemlenebilirlik katmanı.

## 4. Kullanıcı rolleri

Platform Administrator, Organization Owner, Organization Admin, Project Manager, Agent Developer, Agent Operator, Support Agent, Auditor, Viewer. Temel mekanizma RBAC; hassas işlemlerde kaynak/proje/agent/tool seviyesinde ince izinler.

## 5. Modüller ve öncelikler

| Modül | Öne çıkanlar | Öncelik |
|---|---|---|
| Agent Studio | CRUD, şablonlar, sürümleme (immutable), import/export, A/B test | P0–P2 |
| Agent Builder | Görsel workflow editörü + Python/TypeScript SDK, aynı tanım modeli | P0 |
| Channel Management | Website widget, REST API, Telegram (P0); WhatsApp, WebSocket, Mobile SDK (P1); Teams/Slack/E-mail (P2) | P0–P2 |
| Conversation Mgmt | Unified Inbox, atama, human handoff, özet, retention | P0 |
| Memory & Knowledge | 7 hafıza türü, ingestion hattı (Upload→…→Rerank), RAG | P1 |
| Tool Hub | Registry, JSON Schema doğrulama, vault, timeout/retry/idempotency, approval | P0 |
| Orchestration | Single, supervisor/worker, sequential, parallel, conditional, event-driven, scheduled, human approval | P1 |
| Observability | Agent/Workflow/LLM/Tool/Memory/Channel trace'leri, OpenTelemetry | P0 |
| Evaluation | Dataset, regresyon, model karşılaştırma, injection testleri | P1 |
| Governance & Security | RBAC, SSO/OIDC/SAML, vault, PII redaction, audit, egress | P0–P1 |

## 6. Kritik mimari kararlar

1. **Control Plane / Execution Plane ayrımı** — yönetim paneli hatası agent çalışmasını etkilememeli.
2. **Modüler monolith'ten başla** — ilk sürümde 17 ayrı deployment yok; FastAPI modüler backend + ayrı worker'lar (agent, channel, document, observability collector).
3. **Tek tanım modeli** — no-code ve code-first aynı agent/workflow tanımına dönüşür; uyumsuz iki sistem yok.
4. **Kanal soyutlaması** — tüm kanallar ortak `ChannelMessage` formatına çevrilir; runtime kanal tipini bilmez.
5. **Versiyonlar immutable** — her değişiklik yeni sürüm + checksum; rollback sürüm değişimiyle yapılır.
6. **Güvenlik backend'de** — system prompt güvenlik kontrolü değildir; her tool çağrısında policy uygulanır.
7. **LLM parametresi güvenilmez girdi** — tool girdileri JSON Schema ile doğrulanır, asla doğrudan shell/SQL olmaz.
8. **Çift katmanlı tenant izolasyonu** — uygulama scope + PostgreSQL RLS birlikte.
9. **Secret'lar tabloda plaintext yok** — `secret_reference` Vault'a işaret eder.
10. **Maliyet ≠ 0 varsayımı** — yerel modellerde dahili maliyet katsayısı kullanılır.

## 7. Non-functional hedefler

| Alan | Hedef |
|---|---|
| API availability | Production %99.9 (tasarım hedefi) |
| API latency | Yönetim API'lerinde p95 < 300 ms |
| Concurrency | Yatay ölçeklenen worker; 1.000 eşzamanlı execution hedefi |
| Kapasite | 10.000 kayıtlı agent (benchmark ile doğrulanacak hedef) |
| Localization | Türkçe + İngilizce başlangıç |
| Accessibility | WCAG 2.2 AA |
| Backup hedefi (örnek) | RPO 15 dk, RTO 2 saat (tasarım hedefi) |

Not: Agent cevap süresi LLM/tool gecikmesine bağlı olduğundan tek latency garantisi verilmez.

## 8. ADR kaydı (Architecture Decision Records)

| ADR | Karar | Gerekçe |
|---|---|---|
| ADR-001 | Modüler FastAPI monolith + ayrı worker'lar | Servis sınırları netleşmeden 17 deployment operasyon yükü yaratır |
| ADR-002 | PostgreSQL + pgvector başlangıçta | Tek DB'de ilişkisel + vektör; ileride dedicated vector store ayrılabilir |
| ADR-003 | NATS messaging | Hafif, on-prem dostu, air-gap uyumlu |
| ADR-004 | Keycloak/OIDC kimlik | SSO/SAML/MFA hazır; identity servisi ince kalır |
| ADR-005 | Agent tanımı JSON Schema + immutable version | Audit, rollback, A/B test ve import/export tutarlılığı |
| ADR-006 | Runtime adapter (LangGraph destekli) | Framework değişimi veri modelini etkilemez |
| ADR-007 | SSE streaming birincil, WebSocket ikincil | Tek yönlü stream çoğu senaryoda yeterli ve basit |
