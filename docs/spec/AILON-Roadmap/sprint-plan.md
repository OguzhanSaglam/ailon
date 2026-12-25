# AILON — Sprint Planı

## Sprint 1 — Temel Altyapı (Phase 1 başlangıcı)

Hedef: İlk sprint sonunda kullanıcı panelden agent oluşturabilmeli, model bağlayabilmeli, test mesajı gönderebilmeli ve execution sonucunu görebilmeli.

| İş | Çıktı |
|---|---|
| Repository setup | Monorepo iskeleti (`AILON-Monorepo-Skeleton/`) |
| Backend foundation | Modüler FastAPI uygulaması, modül sınırları |
| Frontend foundation | Next.js + TypeScript konsol, ana navigasyon iskeleti |
| Database | PostgreSQL migration'ları (`schema.sql` → Alembic) |
| Authentication | OIDC hazır altyapı (Keycloak), JWT doğrulama middleware |
| Organization | Tenant ve proje yönetimi API + ekranları |
| Agent model | Agent ve version tabloları, immutable sürümleme |
| Model adapter | İlk OpenAI-compatible provider |
| Runtime | Basit agent execution (tek tur, SSE) |
| Observability | Request ID + OpenTelemetry başlangıç |

**Demo kriteri:** "IT Support Agent" şablonundan agent oluştur → yerel vLLM/Ollama modeli bağla → test mesajı gönder → cevabı ve run kaydını panelde gör.

## Sprint 2 — Agent Studio + Deployment

- Agent Studio ekranları: Overview, Configuration, Instructions, Model, Tools sekmeleri
- Agent sürümleme UI: sürüm listesi, diff, rollback
- Deployment API + rolling publish (asenkron)
- Agent şablonları (AG-002): IT Support, Customer Support, HR Assistant

## Sprint 3 — Channels + Conversations

- Website widget embed + tema ayarları
- Telegram adapter (P0)
- Conversation Service: mesaj kaydı, Unified Inbox v1
- ChannelMessage normalize hattı + channel worker

## Sprint 4 — Tool Hub + Policy

- Tool registry + JSON Schema doğrulama
- Policy engine v1: allowlist, scope kontrolü, audit kaydı
- Human approval akışı (temel): bekleyen onay kuyruğu + karar API
- İlk iki kurumsal tool: `get_customer`, `get_order_status` (demo entegrasyonları)

## Sprint 5 — Observability + Dashboard

- Trace Explorer v1: span ağacı, token/latency bilgileri
- Dashboard: aktif agent/workflow, execution, başarı/hata, token, maliyet, kanal dağılımı
- Alarm v1: hata oranı eşiği, model down bildirimi

## Sprint 6 — Knowledge + Memory (Phase 3 başlangıcı)

- Doküman yükleme + ingestion worker (PDF/DOCX/TXT)
- pgvector indexleme + RAG retrieval (metadata filtreli)
- Memory Service v1: episodic + semantic kayıtlar

## Ritüel önerisi

- 2 haftalık sprint; sprint sonu demo zorunlu.
- Her sprint sonunda AC kriterleri ilgili modül için doğrulanır (`AILON-Testing/`).
- Migration olmadan production şema değişmez; her PR'da test + OpenAPI güncellemesi.
