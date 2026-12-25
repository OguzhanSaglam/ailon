# Installation

**English** | [Türkçe](KURULUM.md)

## Single server (Docker Compose)

```bash
./deploy/install.sh --domain ailon.example.com --org "Your Company" --email admin@example.com
```

| Situation | Option |
|---|---|
| Public domain | None; a Let's Encrypt certificate is obtained automatically (ports 80 and 443 must be open) |
| Your own certificate | Put `tls.crt` and `tls.key` in `deploy/certs/` and use `--tls certs` |
| Turkish as the default message language | `--lang tr` (writes `DEFAULT_LANGUAGE` to `.env`; each organization can choose its own under Settings) |
| Closed network or trial | `--tls internal` (Caddy creates its own CA, which browsers must be told to trust) |

The script can be run again; an existing `.env` and data are kept. **Back up `.env` somewhere safe:** without `MASTER_KEY`, secrets in the built-in store can never be opened again.

Only ports 80 and 443 are exposed. PostgreSQL, Redis, NATS and MinIO sit on a network with no outbound access.

### Connecting a model

Console → Models → Connect model.

| Service | Address | Note |
|---|---|---|
| vLLM | `http://server:8000` | For tool use, start with `--enable-auto-tool-choice --tool-call-parser <model>` |
| Ollama | `http://host.docker.internal:11434` (same server) | Set `OLLAMA_HOST=0.0.0.0` and pick a model that supports tools |
| llama.cpp | `http://server:8080` | Start with `--jinja` |
| OpenAI-compatible | `https://.../v1` | The API key is kept in the encrypted store |

### Tools for internal systems

By default tools cannot reach internal addresses. List the allowed hosts in `.env`, then run `docker compose up -d`:

```
INTERNAL_TOOL_HOSTS=erp.example.local,10.0.4.12:8080
```

External addresses need network permission on both the tool and the agent's policy.

### SSO (Keycloak / OIDC)

With the bundled Keycloak: run `docker compose --profile sso up -d`, uncomment `OIDC_ISSUER` and `OIDC_INTERNAL_ISSUER` in `.env`, then run `docker compose up -d`. The admin console is at `https://your-domain/auth`; SAML providers and MFA are configured there.

For your own OIDC provider set `OIDC_ISSUER`, `OIDC_CLIENT_ID` and `OIDC_CLIENT_SECRET`. The redirect address is `https://your-domain/api/v1/auth/sso/callback`. Users must exist in AILON first (matched by email). To admit everyone as a viewer, set `OIDC_AUTO_PROVISION_ORG=<organization slug>`.

### Monitoring

Run `docker compose --profile observability up -d` and set `OTEL_EXPORTER_OTLP_ENDPOINT` and `PROMETHEUS_URL` in `.env`. Grafana only listens on the server itself, at `127.0.0.1:3001`; use an SSH tunnel.

## Kubernetes (Helm)

PostgreSQL (with pgvector), Redis, NATS and S3-compatible storage must already be available; the chart does not install them.

```bash
kubectl create namespace ailon-system
kubectl -n ailon-system create secret generic ailon-secrets \
  --from-literal=JWT_SECRET=$(openssl rand -hex 32) --from-literal=MASTER_KEY=$(openssl rand -hex 32) \
  --from-literal=ADMIN_DATABASE_URL=postgresql://ailon:...@pg:5432/ailon \
  --from-literal=DATABASE_URL=postgresql://ailon_app:...@pg:5432/ailon \
  --from-literal=REDIS_URL=... --from-literal=NATS_URL=... --from-literal=S3_ACCESS_KEY=... --from-literal=S3_SECRET_KEY=...
helm upgrade --install ailon infrastructure/helm/ailon -n ailon-system --set domain=ailon.example.com
kubectl -n ailon-system exec deploy/ailon-api -- env ADMIN_DATABASE_URL=... AILON_ADMIN_PASSWORD=... \
  python -m ailon.seed bootstrap --org "Your Company" --slug your-company --email admin@example.com
```

`ADMIN_DATABASE_URL` is given to the migration job only. That user must be able to create roles and the `pgcrypto` and `vector` extensions.

## Air-gapped install

On a connected machine, `./infrastructure/airgap/bundle.sh` creates the package: images, files, dependency lists and a SHA-256 list, signed if `SIGNING_KEY` is set. On the target server:

```bash
PUBLIC_KEY=release.pem ./load.sh /opt/ailon
cd /opt/ailon && ./deploy/install.sh --no-build --tls internal --domain ailon.example.local --org "Your Company" --email ...
```

External channels such as Telegram do not work without internet access.
