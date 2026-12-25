# AILON — Security Architecture

Güvenlik, kurumsal müşteride ürünün merkezindedir. Temel ilke: **agent'ın system prompt'una yazılan talimat bir güvenlik kontrolü değildir.** Gerçek yetkilendirme her tool çağrısında backend tarafından uygulanır.

## 1. Güvenlik katmanları

| Katman | Gereksinim |
|---|---|
| Identity | OIDC, SAML, MFA (Keycloak) |
| Authorization | RBAC + kaynak bazlı izin |
| API | OAuth2/JWT, API key, rate limit |
| Secrets | Vault entegrasyonu (`secret_reference`) |
| Database | Encryption at rest/in transit, Row-Level Security |
| Network | Network policy, egress control |
| Runtime | Sandbox + resource limit (CPU/memory/süre) |
| LLM | Prompt injection kontrolleri |
| Tools | Allowlist + approval |
| Data | PII masking/redaction, retention, deletion |
| Audit | Değiştirilemez audit kayıtları |
| Supply chain | SBOM, image signing |

## 2. RBAC matrisi

Roller: Platform Administrator, Organization Owner, Organization Admin, Project Manager, Agent Developer, Agent Operator, Support Agent, Auditor, Viewer.

| Yetenek | Platform Admin | Org Owner | Org Admin | Project Mgr | Agent Developer | Agent Operator | Support Agent | Auditor | Viewer |
|---|---|---|---|---|---|---|---|---|---|
| Cluster/sistem ayarları | ✓ | | | | | | | | |
| Kullanıcı/rol yönetimi | ✓ | ✓ | ✓ | | | | | | |
| Proje oluşturma | | ✓ | ✓ | ✓ | | | | | |
| Agent oluşturma/düzenleme | | ✓ | ✓ | ✓ | ✓ | | | | |
| Agent yayınlama (deployment) | | ✓ | ✓ | ✓ | | ✓ | | | |
| Tool tanımlama | | ✓ | ✓ | ✓ | ✓ | | | | |
| Tool çalıştırma (manuel) | | ✓ | ✓ | ✓ | ✓ | ✓ | | | |
| Onay verme | | ✓ | ✓ | ✓ | | ✓ | | | |
| Konuşma görüntüleme | | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | | |
| Konuşma devralma (handoff) | | ✓ | ✓ | ✓ | | ✓ | ✓ | | |
| Trace görüntüleme | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | | ✓ | |
| Audit log görüntüleme | ✓ | ✓ | ✓ | ✓ | | | | ✓ | |
| Policy düzenleme | ✓ | ✓ | ✓ | | | | | | |
| Salt okunur | | | | | | | | | ✓ |

Hassas işlemlerde proje/agent/tool seviyesinde ince izinler RBAC'in üzerine eklenir (bkz. `policies/`).

## 3. Agent güvenlik politikası

Her agent için bir policy profili tanımlanır (`policies/customer-support-policy.json` örneğine bakın):

- `tools.allowed` / `tools.denied` — allowlist/denylist
- `data_access.allowed_scopes` — örn. `customer:read`, `orders:read`
- `external_network` — varsayılan kapalı
- `human_approval` — onaysız çalışamayacak işlemler (`payment.refund`, `account.delete`)

Policy Engine, her tool çağrısında (LLM'in ürettiği parametreler dahil) şu sırayı uygular:

1. Agent allowlist'inde tool var mı?
2. Çağıran kullanıcı/agent'ın scope'ları yeterli mi?
3. İşlem `human_approval` listesinde mi?
4. Girdi JSON Schema'ya uygun mu?
5. Egress/network politikası uygun mu?
6. Rate limit / quota doldu mu?

## 4. Human approval akışı

```
Agent işlem ister → Policy Engine → Onay gerekli mi?
  Hayır → Tool çalışır → Audit
  Evet  → Approval kaydı (istenen işlem + parametreler + checksum + etki)
          → Operatöre bildirim → Karar (approved/rejected)
          → Onaylandıysa tool çalışır / reddedildiyse agent'a red döner
          → Audit → Agent run resume
```

Bkz. `../AILON-Architecture/diagrams/human-approval-flow.mmd`.

Kurallar:
- Onay bir popup değildir: istek sahibi, işlem, parametreler, etki, onaylayan, zaman ve sonuç kaydedilir.
- Onay sonrası parametreler değişirse eski onay **geçersizdir** (checksum kontrolü).
- Onay kararı veren kullanıcının kimliği ve zamanı audit'e yazılır.
- Bekleyen workflow, süreç restart edilse bile state'ten devam eder.

## 5. Tenant izolasyonu (çift katman)

On-premise olsa bile tenant izolasyonu zorunlu:

- Her iş tablosunda proje/organizasyon ilişkisi + her API isteğinde tenant context.
- **PostgreSQL Row-Level Security** — yalnızca uygulama `WHERE organization_id = ...` filtresine güvenilmez.
- Cache key'lerinde tenant+proje kimliği; vector search'te metadata filtresi; object storage'da tenant bazlı prefix.
- Audit kayıtlarında tenant bağlamı.

## 6. Prompt injection savunmaları

- Sistem talimatları ile kullanıcı girdisi katman ayrımı; retrieve edilen dokümanlar "veri" olarak işaretlenir, talimat olarak değil.
- Tool girdileri JSON Schema ile doğrulanır; LLM parametresi asla doğrudan shell/SQL olmaz.
- Injection testleri CI/CD'de zorunlu (bkz. `../AILON-Testing/`).
- Hassas veri trace/log'larda maskelenir; PII redaction politikası organizasyon bazlıdır.

## 7. Runtime güvenliği

- Kullanıcı kodu ayrı container/sandbox; CPU/memory/süre/eşzamanlılık limiti; izole dosya sistemi; egress policy; secret erişimi yalnızca izinli kanalla.
- Tool çağrısı ≠ arbitrary code execution; ikisi ayrılır.

## 8. Audit ve uyumluluk

- Audit kayıtları uygulama seviyesinde değiştirilemez (INSERT-only rol, UPDATE/DELETE revoke).
- Yüksek güvenlik ortamında ayrı audit deposu / dış log hedefi.
- Veri retention ve deletion organizasyon bazlı politika ile; encryption at rest/in transit; backup/restore prosedürü (`../AILON-Deployment/`).

## 9. Supply chain

- Docker image'ları ve release paketleri imzalanır; SBOM üretilir; checksum doğrulaması air-gap kurulumunda zorunlu.
- Secret ve müşteri verisi hiçbir zaman Git'e girmez.
