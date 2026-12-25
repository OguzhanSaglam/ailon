# AILON — Test ve Kabul Kriterleri

## 1. Kabul kriterleri

| ID | Test | Kabul kriteri |
|---|---|---|
| AC-01 | Agent oluşturma | Agent kaydı oluşturulur ve sürümlenir |
| AC-02 | Agent çalıştırma | Geçerli modelle cevap üretir |
| AC-03 | Model fallback | Birincil model hata verince policy'deki alternatif denenir |
| AC-04 | Widget | Yetkili domain'de çalışır |
| AC-05 | Telegram | Mesaj alır ve yanıt gönderir |
| AC-06 | Tool permissions | Yetkisiz tool çağrısı reddedilir |
| AC-07 | Approval | Onay gerektiren işlem onaysız çalışmaz |
| AC-08 | Trace | Her execution trace ile ilişkilendirilir |
| AC-09 | Memory | Yetkisiz tenant verisi retrieval edilemez |
| AC-10 | Versioning | Eski sürüme rollback yapılabilir |
| AC-11 | Isolation | Bir tenant diğerinin kayıtlarına erişemez |
| AC-12 | Backup | Yedekten restore doğrulanır |
| AC-13 | Evaluation | Test sonuçları sürümle ilişkilendirilir |
| AC-14 | Air-gap | Paketler internet olmadan kurulabilir |

## 2. Kritik otomasyon testleri (CI/CD'de zorunlu)

- Tenant A'nın Tenant B'nin agent'ını çağırmaya çalışması.
- Agent'ın yetkisiz tool çağırması.
- Prompt injection ile gizli veriye erişim denemesi.
- Modelin timeout vermesi.
- Tool'un tekrar tekrar hata vermesi.
- Worker'ın execution ortasında kapanması.
- Approval bekleyen workflow'un yeniden başlatılması.
- Aynı webhook'un birden fazla gelmesi (idempotency).
- Agent versiyonu değişirken devam eden konuşmalar.
- Backup'tan bütün sistemin geri yüklenmesi.

## 3. Test katmanları

| Katman | Kapsam | Araç önerisi |
|---|---|---|
| Unit | Modül içi fonksiyonlar, schema doğrulama | pytest / vitest |
| Integration | API + DB + NATS sözleşmeleri | pytest + testcontainers |
| Security | Tenant izolasyonu, tool permission, injection | Özel güvenlik test paketi |
| Performance | Kapasite hedefleri (1.000 eşzamanlı execution) | k6 / Locust |
| E2E | Agent oluştur → yayınla → kanaldan mesaj → trace | Playwright |

## 4. Kalite kapıları

- Her PR: unit + integration testleri yeşil, OpenAPI şeması güncel.
- Migration olmadan production şema değişikliği merge edilmez.
- Güvenlik testleri (AC-06, AC-07, AC-09, AC-11) her release'te koşulur.
- Evaluation sonuçları sürümle ilişkilendirilir; regresyon eşiği aşılırsa release bloklanır.
