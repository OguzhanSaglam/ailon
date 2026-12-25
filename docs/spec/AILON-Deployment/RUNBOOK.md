# AILON — Deployment Runbook

## 1. Profiller

| Profil | İçerik | Kullanım |
|---|---|---|
| Development | Tek node, düşük kaynak (`docker-compose.yml`) | Geliştirme |
| Pilot | Küçük Kubernetes cluster (Helm) | PoC |
| Production | HA control plane + worker (Helm) | Canlı ortam |
| Air-gapped | İnternet bağlantısız | Yüksek güvenlik |

## 2. Kubernetes namespace yapısı

```
ailon-system        → api-gateway, identity, organization, agent-management, model-router, notification
ailon-runtime       → agent-workers, workflow-workers, tool-workers, channel-workers
ailon-data          → postgresql, redis, nats, minio, vector-store
ailon-observability → otel-collector, prometheus, grafana, loki, tempo
ailon-inference     → vllm, ollama, custom-model-endpoints
```

İlk sürümde namespace'ler mantıksal sınırları gösterir; her modül ayrı deployment olmak zorunda değildir (modüler monolith + ayrı worker'lar).

## 3. Kurulum (Helm)

```bash
kubectl create namespace ailon-system ailon-runtime ailon-data ailon-observability ailon-inference
helm upgrade --install ailon ./helm/ailon \
  --namespace ailon-system \
  -f values-production.yaml
```

## 4. Air-gapped kurulum

- Container image mirror + Helm chart repository (iç registry).
- Model dosyası import; offline license activation; offline update paketi.
- Internal DNS + internal certificate authority; offline dokümantasyon.
- Tüm image/paketlerde checksum + imza doğrulaması; SBOM bilgisi zorunlu.
- Not: WhatsApp/Telegram gibi dış sağlayıcılar internet erişimi ve webhook gerektirir; air-gap bu gereksinimi ortadan kaldırmaz.

## 5. Kaynak yönetimi ve model server entegrasyonu

Desteklenen hedefler: vLLM, Ollama, llama.cpp server, OpenAI-compatible endpoint, özel inference servisleri. GPU izleme: NVIDIA DCGM Exporter; AMD için ROCm/Prometheus exporter adaptörleri değerlendirilir. AILON inference'ı yönetmek zorunda değildir; izler ve entegre eder.

## 6. Yedekleme ve felaket kurtarma

- PostgreSQL backup (örn. WAL arşivleme / pgBackRest), object storage backup.
- Workflow/agent definition export; secret manager backup; encryption key recovery; persistent volume backup.
- Restore testleri düzenli yapılır (AC-12).
- Örnek production hedefi: **RPO 15 dk, RTO 2 saat** — bunlar garanti değil, tasarım hedefidir; müşteri ortamına göre belirlenir.

## 7. Güncelleme ve rollback

- Helm upgrade + rolling deployment; agent sürüm rollback'i deployment üzerinden (bkz. API spec).
- Migration'lar ileri/geri uyumlu yazılır; production şeması migration olmadan değişmez.
- Image'lar imzalanır; release paketleri checksum ile doğrulanır.
