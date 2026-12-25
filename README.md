# AILON

**English** | [Türkçe](README.tr.md)

A self-hosted platform where organizations design, run, govern and observe their AI agents on their own infrastructure.

![Overview](docs/images/overview-en.png)

## Production install

You need a Linux server with Docker Engine 24+ and Compose v2 (at least 4 cores and 8 GB RAM), a domain name pointing to it, and a language model service it can reach.

```bash
./deploy/install.sh --domain ailon.example.com --org "Your Company" --email admin@example.com
```

The script generates the secrets (`.env`), builds the images, prepares the database, obtains a TLS certificate and shows the administrator password once. On first sign-in the console walks you through the rest: connect a model, upload documents, create an agent, test and deploy it, then connect a channel.

Company certificates, SSO, monitoring and Kubernetes: [docs/INSTALL.md](docs/INSTALL.md). Backups, updates and troubleshooting: [docs/OPERATIONS.md](docs/OPERATIONS.md).

**Models:** AILON does not ship a model. Connect vLLM, Ollama, llama.cpp server or any OpenAI-compatible service.

## Features

| | |
|---|---|
| Agents | Templates, immutable versions with diffs, playground, rolling and canary deployment, rollback, import/export |
| Tools | HTTP API, MCP and built-in tools; every call passes allowlist → scopes → approval → schema → egress → rate limit |
| Human approval | Approvals are bound to a checksum of the parameters; runs wait durably until someone decides |
| Workflows | Visual editor with agent, model, tool, memory, condition, parallel, approval, webhook and error steps; cron and event triggers; step-by-step debugging |
| Knowledge and memory | PDF, DOCX, XLSX, CSV, TXT, MD and HTML ingestion, hybrid search, cited sources, per-user memory |
| Channels | Website widget, Telegram, REST API, WebSocket; one inbox with human handoff |
| Observability | Step-by-step traces, metrics, alerts, OpenTelemetry and Prometheus output |
| Evaluation | Test sets, version comparison, optional gate that blocks low-scoring releases |
| Security | Tenant isolation with PostgreSQL RLS, RBAC, SSO (OIDC), encrypted secret store or Vault, append-only audit log, PII masking |

The console and the server speak English and Turkish. Error messages follow the `Accept-Language` header (the console sends the language you picked); alerts, notifications and platform messages to end users follow the organization's language, set under Settings. The demo data set and the code comments are in Turkish.

Status against the specification and known limits: [docs/STATUS.md](docs/STATUS.md).

## Layout

```
services/api        FastAPI control plane and workers (ailon/modules, ailon/runtime, ailon/workers)
services/mock-llm   Fake model, for tests and demos only
apps/web-console    Next.js console          apps/web-widget   Chat window for websites
packages            Python SDK, TypeScript SDK, JSON Schemas
database            Migrations and demo documents
deploy              Install, backup, restore, TLS       infrastructure   Helm, monitoring, Keycloak, air-gap
tests               unit, integration, security, e2e, performance
docs/spec           Original PRD and specification package (Turkish)
```

## Development

With PostgreSQL 16 + pgvector, Redis 7 and NATS 2.10 running locally:

```bash
make bootstrap && make migrate && make dev     # API on :8000
AILON_ADMIN_PASSWORD=at-least-12-chars make demo-seed
make console                                   # console on :3000
make test                                      # runs against real PostgreSQL and Redis
```

Demo mode (`DEMO_MODE=true`) enables sample server, customer and order tools. It cannot be started with `ENV=production`.
