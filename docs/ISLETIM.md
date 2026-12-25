# İşletim

[English](OPERATIONS.md) | **Türkçe**

## Yedekleme

```bash
./deploy/backup.sh                      # backups/ailon-<tarih>: veritabanı + dosyalar + checksum
15 * * * * cd /opt/ailon && ./deploy/backup.sh >> /var/log/ailon-backup.log 2>&1
```

`KEEP` kaç yedek tutulacağını belirler (48). Yedekleri başka bir makineye kopyalayın ve `.env` dosyasını ayrı saklayın. On beş dakikadan kısa veri kaybı hedefi (RPO) için bu komut yetmez; PostgreSQL WAL arşivlemesi (pgBackRest) kurun.

## Geri yükleme

```bash
./deploy/restore.sh backups/ailon-20261225T120000Z --yes
```

Mevcut verinin üzerine yazar, önce checksum doğrular. Üç ayda bir boş bir sunucuda deneyin.

## Güncelleme

Yedek alın, yeni sürümü açın, `./deploy/install.sh` çalıştırın. Migration'lar uygulama başlamadan çalışır; başarısız olursa eski sürüm yerinde kalır. Uygulanmış bir migration dosyası değiştirilirse sistem başlamayı reddeder.

## Ölçekleme

| Belirti | Yapılacak |
|---|---|
| Altyapı ekranında kapasite dolu, kuyruk büyüyor | `docker compose up -d --scale agent-worker=4` |
| Doküman işleme yavaş | `--scale document-worker=2` |
| Konsol yavaş | PostgreSQL belleği (`PG_SHARED_BUFFERS`), sonra Kubernetes'e geçiş |

Ölçüm (2 çekirdek; veritabanı, API, worker ve sahte model aynı makinede): aynı anda gönderilen 1.000 çalışmanın tamamı kayıpsız bitti, saniyede yaklaşık 34 çalışma. Gerçek hızı modeliniz belirler. Kendi ortamınız için `tests/performance/load.py`.

## Sorun giderme

| Belirti | Bakılacak yer |
|---|---|
| Agent yanıt vermiyor | Altyapı ekranında worker var mı; `docker compose logs agent-worker` |
| "Model yanıt veremedi" | Modeller → Bağlantıyı sına. Üç hatadan sonra sağlayıcı 30 sn devre dışı kalır, yedek model kullanılır |
| Tool "Reddedildi" | Trace'te hangi kontrolün reddettiği yazar; Politikalar ekranı |
| "Dış ağ kapalı" / "kurum içi adrese çözümleniyor" | Dış ağ izni veya `INTERNAL_TOOL_HOSTS` |
| Widget açılmıyor | Kanalın izinli alan adları; port varsa port da yazılmalı |
| Vazgeçilen iş | `SELECT kind, last_error FROM jobs WHERE status = 'dead'` |

Her API hatasında `request_id` vardır; denetim kaydında aynı kimlikle aranır.

## Güvenlik notları

- `ailon_app` veritabanı rolü RLS'i atlayamaz; denetim kaydını ve agent sürümlerini değiştiremez.
- Tool'lara giden secret'lar yalnızca referansla tutulur: `local://` (AES-256-GCM kasa), `vault://mount/yol/anahtar` (kuruma özel `ailon/<kurum kimliği>/` altına sabitlenir), `env://AILON_SECRET_*`.
- Worker onaylı bir işlemin tam ortasında kapanırsa sonuç bilinemez; işlem tekrarlanmaz, "sonucu doğrulanamadı" olarak bildirilir.
- Saklama süresi Ayarlar ekranındadır; denetim kayıtlarına uygulanmaz.
