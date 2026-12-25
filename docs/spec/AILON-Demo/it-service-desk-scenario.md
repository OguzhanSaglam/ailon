# AILON — İlk Demo Senaryosu: Kurumsal IT Service Desk

Bu senaryo hem teknik altyapıyı hem de AILON'un kurumsal yeteneklerini tek demo içinde gösterir: kanal, kimlik, knowledge, tool, approval, conversation ve trace modüllerinin tamamı çalışır.

## Senaryo akışı

Kullanıcı Teams veya web üzerinden yazar: **"Sunucuma erişemiyorum, bağlantı hatası alıyorum."**

AILON'un yaptığı adımlar:

1. Mesajı alır (Channel Gateway → ChannelMessage normalize).
2. Kullanıcının kimliğini ve projesini doğrular (tenant resolution + RBAC).
3. IT Support Agent'ı çağırır (aktif sürüm).
4. Kurumsal bilgi tabanında ilgili dokümanları arar (RAG retrieval, metadata filtreli).
5. Monitoring Tool ile yetkili sistem durumunu sorgular (policy kontrolünden geçer).
6. Sorunu çözebilecekse kontrollü bir işlem önerir.
7. Değişiklik yapması gerekiyorsa onay ister (human approval akışı).
8. İşlem sonucunu kullanıcıya iletir (aynı kanaldan).
9. Conversation ve trace kaydı oluşturur.
10. Sonucu değerlendirme sistemine aktarır (evaluation feedback loop).

## Demo için gerekli kurulum

| Bileşen | Detay |
|---|---|
| Agent | "IT Support Agent" şablonu, model: yerel vLLM/Ollama |
| Knowledge base | Örnek IT dokümanları (ağ sorun giderme, VPN, sunucu erişimi) |
| Tool'lar | `search_knowledge_base`, `get_server_status` (monitoring), `restart_service` (approval'lı) |
| Policy | `restart_service` → human_approval listesinde; external_network kapalı |
| Kanallar | Website widget + Telegram |
| Gösterilecek ekranlar | Agent Studio, Conversation Inbox, Approval kuyruğu, Trace Explorer, Dashboard |

## Demo konuşma metni (örnek)

- **Kullanıcı:** Sunucuma erişemiyorum, bağlantı hatası alıyorum.
- **Agent:** Bilgi tabanında "sunucu bağlantı hatası" dokümanını bulur, `get_server_status` ile sunucunun ayakta ama ağ arayüzünün down olduğunu tespit eder.
- **Agent:** "Ağ arayüzünü yeniden başlatmayı öneriyorum. Onayınız gerekiyor." → approval kaydı oluşur.
- **Operatör:** Panelden onayı verir.
- **Agent:** İşlem sonucunu bildirir, konuşma özeti ve trace kaydı oluşturulur.

## Başarı ölçütleri

- Mesaj → cevap süresi ve trace bütünlüğü (AC-08).
- Yetkisiz işlem denemesinde tool reddi (AC-06).
- Onay olmadan `restart_service` çalışmaması (AC-07).
- Tüm adımların audit log'da görünmesi.
