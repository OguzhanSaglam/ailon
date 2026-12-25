# AILON — UI/UX Konseptleri

Enterprise Control Center olarak tasarlanan arayüz, modüler bir yönetim panelidir. Her ekran ayrı bir sayfa olarak tasarlanır; ortak şablon zorunluluğu yoktur, ancak navigasyon ve tasarım dili tutarlıdır.

## 1. Ana navigasyon

```
AILON  ● Connected

ENTERPRISE CONTROL CENTER
  Overview
  Projects
  Agents
  Workflows
  Conversations
  Channels

INTELLIGENCE
  Memory & Knowledge
  Tools & Integrations
  Evaluations

OPERATIONS
  Observability
  Trace Explorer
  Alerts
  Infrastructure
  Model Registry

ADMINISTRATION
  Users & Roles
  Governance
  Audit Logs
  Settings
```

## 2. Dashboard (Overview)

Gösterilecekler: aktif agent sayısı, aktif workflow sayısı, günlük agent execution, başarı/hata oranları, ortalama response time, token kullanımı, model maliyeti, kanal dağılımı, son olaylar, kritik alarmlar, model ve altyapı sağlık durumu.

Dashboard kullanıcı rolüne göre farklılaşır: yönetici iş sonuçlarını, operatör hataları, altyapı yöneticisi GPU ve runtime durumunu öncelikli görür.

Mockup: `mockups/dashboard.png` (konsept görsel — bkz. `dashboard-concept.html` kaynak).

## 3. Agent detay ekranı

Sekmeler: Overview, Configuration, Instructions, Model, Tools, Memory, Knowledge, Channels, Workflows, Runs, Evaluations, Versions, Permissions.

Her sekme agent'ın tek tanım modelinden beslenir; sürüm değişimi tüm sekmelerde tutarlı görünür. Versions sekmesinde immutable sürüm listesi, checksum, diff ve rollback aksiyonu bulunur.

## 4. Trace Explorer

Conversation–Agent Run ilişkisi, parent/child span ağacı, LLM request/response, token kullanımı, tool input/output, memory retrieval, hata stack trace, latency waterfall, ilgili loglar ve hassas veri maskeleme.

## 5. Workflow Builder

Node palette, canvas, connection validation, node configuration, input/output schema, debug modu, step execution, execution history, workflow versioning, publish ve rollback.

UX kararı: Agent oluşturmak ile workflow oluşturmak iki ayrı ekran olmalı; ancak aynı agent'lar workflow node'u olarak kullanılabilmelidir.

## 6. Tasarım ilkeleri

- **Rol bazlı ana sayfa:** Aynı dashboard herkes için aynı değildir.
- **Yoğunluk ve taranabilirlik:** Enterprise kullanıcı hızlı tarama yapar; kartlar ve tablolar net hiyerarşi taşır.
- **Durum her yerde görünür:** Agent, deployment ve run durumları renk + ikon + metin üçlüsüyle gösterilir (yalnız renge dayanılmaz).
- **Karanlık tema öncelikli kontrol merkezi estetiği:** Operasyon ekipleri uzun süre izleme yaptığı için düşük göz yorgunluğu hedeflenir.
- **Erişilebilirlik:** WCAG 2.2 AA hedefi; Türkçe ve İngilizce başlangıç.
- **Geri alınabilirlik hissi:** Publish/rollback, sürüm geçmişi ve onay akışları her ekrandan ulaşılabilir olmalı.

## 7. Ekran envanteri

| Ekran | Öncelik | Ana içerik |
|---|---|---|
| Dashboard | P0 | KPI kartları, kanal dağılımı, alarm listesi, sağlık durumu |
| Projects | P0 | Proje listesi, tenant bağlamı |
| Agents listesi | P0 | Durum, aktif sürüm, son run özeti |
| Agent Studio | P0 | Sekmeli yapılandırma, model seçimi, tool bağlama |
| Agent Versions | P0 | Sürüm geçmişi, diff, rollback |
| Workflow Builder | P1 | Node canvas, debug, step execution |
| Conversations (Inbox) | P0 | Unified inbox, atama, handoff |
| Trace Explorer | P0 | Span ağacı, waterfall, maskeli payload'lar |
| Approvals | P1 | Bekleyen onay kuyruğu, karar geçmişi |
| Model Registry | P0 | Provider'lar, sağlık, maliyet katsayıları |
| Audit Logs | P1 | Filtrelenebilir audit akışı |
