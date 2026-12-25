# Şartnameye göre durum

[English](STATUS.md) | **Türkçe**

## Doğrulananlar

Gerçek PostgreSQL 16 + pgvector, Redis 7 ve NATS 2.10 üzerinde, ayrı API ve worker süreçleriyle: otomatik testler (`make test`), tarayıcıda uçtan uca iki akış (`tests/e2e`), TLS vekili arkasında production ayarlarıyla temiz kurulum.

| Kriter | Durum | Test |
|---|---|---|
| AC-01 … AC-11, AC-13 | Geçti | `tests/integration/test_acceptance.py`, `tests/security` |
| AC-12 yedekten geri yükleme | Geçti (doğrudan PostgreSQL ve dosya klasörüyle) | `tests/integration/test_operations.py` |
| AC-14 internetsiz paket | Mekanizma geçti (küçük bir yerel imajla) | aynı dosya |
| Kritik senaryolar (worker çökmesi, tekrar eden webhook, sürüm geçişi, onay sonrası parametre değişimi…) | Geçti | `test_runtime.py`, `test_security.py` |

## Henüz doğrulanmayanlar

Geliştirme ortamında Docker Hub'a erişim ve gerçek bir model yoktu. İlk kurulumda bunları kontrol edin:

- **Docker imajlarının derlenmesi ve Compose yığınının ayağa kalkması.** Compose dosyası sözdizimi olarak doğrulandı, aynı topoloji konteynersiz çalıştırıldı.
- **Gerçek dil modeliyle davranış.** Bağlantı katmanı OpenAI sözleşmesini uygulayan test sunucusuyla sınandı. Yanıt kalitesi ve tool seçimi modele bağlıdır; Değerlendirme ekranında kendi test setinizle ölçün.
- **Gerçek Telegram botu, Keycloak ve Vault.** Aynı protokolü konuşan test sunucularıyla sınandı.
- **Helm chart.** Şablonlar işlendi ve YAML olarak doğrulandı; bir kümeye kurulmadı.
- **Grafana, Tempo ve Prometheus yapılandırması.** Çalıştırılmadı. AILON'un OTLP çıkışı sınandı.

## Yapılmayanlar

| Konu | Not |
|---|---|
| WhatsApp, Teams, Slack, e-posta, mobil SDK | Kanal katmanı hazır; adapter'ları yazılmadı |
| `code` ve `database` türü tool | Bilinçli olarak reddedilir. Kod çalıştırma ayrı bir sandbox, SQL ise parametreli bir API ister |
| Dosya, görsel ve ses mesajları | Yalnızca metin |
| SharePoint, web sitesi, SQL kaynaklarından otomatik doküman çekme; taranmış PDF için OCR | Dosya yüklenir |
| Şablon pazaryeri, model hakem puanlaması | Değerlendirme kontrolleri kurallıdır |
| Loki | Loglar konteyner çıktısındadır |
| İmaj imzalama | Air-gap paketi imzalanır; imaj imzası için cosign ekleyin |
| Bağımsız sızma testi | Production'a açmadan önce yaptırın |

## Şartnamede düzeltilenler

1. `user_roles` birincil anahtarı `project_id` içeriyordu; PostgreSQL bu yüzden kurum geneli rolü (NULL) kabul etmezdi. Benzersiz indekse çevrildi.
2. 23 tabloda RLS açıktı ama yalnızca 4'ünde policy vardı; uygulama rolü diğerlerinde hiçbir satır göremezdi. Bütün tenant tablolarına policy yazıldı, eksik tablolarda RLS açıldı.
3. `REVOKE ... FROM ailon_app` var olmayan bir role uygulanıyordu; rol migration'dan önce oluşturulur.
4. `tool_executions.agent_run_id` zorunluydu; workflow'daki tool adımları kaydedilemezdi.
5. Compose dosyası olmayan yapılandırma dosyalarına ve servis klasörlerine işaret ediyordu, NATS ve MinIO korumasızdı.
6. Kuyruk doğruluğu NATS yerine PostgreSQL'e dayanır (lease'li `jobs` tablosu). NATS olay yayını ve worker uyandırma içindir; düşerse sistem yavaşlar ama iş kaybetmez.
7. LangGraph isteğe bağlıdır (`AGENT_RUNTIME=langgraph`, `pip install langgraph`); paket varsayılan imajda yoktur. İki çalışma biçimi de kabul testlerini geçer.
