# Status against the specification

**English** | [Türkçe](DURUM.md)

## Verified

On real PostgreSQL 16 + pgvector, Redis 7 and NATS 2.10 with separate API and worker processes: the automated tests (`make test`), two end-to-end browser flows (`tests/e2e`), and a clean install with production settings behind a TLS proxy.

| Criterion | Status | Test |
|---|---|---|
| AC-01 … AC-11, AC-13 | Passed | `tests/integration/test_acceptance.py`, `tests/security` |
| AC-12 restore from backup | Passed (directly against PostgreSQL and a file folder) | `tests/integration/test_operations.py` |
| AC-14 air-gapped package | Mechanism passed (with a small local image) | same file |
| Critical scenarios (worker crash, repeated webhook, version change, changed parameters after approval…) | Passed | `test_runtime.py`, `test_security.py` |

## Not verified yet

Check these on your first install:

- **The full Compose stack.** The images build in CI; the same topology was run without containers.
- **Behavior with a real language model.** The connection layer was tested against a server that follows the OpenAI contract. Answer quality and tool choice depend on the model; measure them with your own test set on the Evaluations page.
- **A real Telegram bot, Keycloak and Vault.** Tested against stand-in servers speaking the same protocols.
- **The Helm chart.** `helm lint` and `helm template` pass in CI; it has not been installed on a cluster.
- **Grafana, Tempo and Prometheus configuration.** Not run. AILON's OTLP output was tested.

## Not built

| Topic | Note |
|---|---|
| WhatsApp, Teams, Slack, email, mobile SDK | The channel layer is ready; the adapters are not written |
| `code` and `database` tool types | Refused on purpose: code needs a separate sandbox, SQL needs a parameterized API |
| File, image and audio messages | Text only |
| Automatic import from SharePoint, websites or SQL; OCR for scanned PDFs | Files are uploaded |
| Template marketplace, model-based grading | Evaluation checks are rule-based |
| Loki | Logs go to container output |
| Image signing | The air-gapped package is signed; add cosign for images |
| Independent penetration test | Do this before opening to production |

## Corrections to the specification

1. The primary key of `user_roles` included `project_id`, so PostgreSQL would have refused organization-wide roles (NULL). It is now a unique index.
2. RLS was enabled on 23 tables but only 4 had a policy, so the application role would have seen no rows in the others. Every tenant table now has a policy, and RLS was enabled where it was missing.
3. `REVOKE ... FROM ailon_app` targeted a role that did not exist; the role is now created before migrations.
4. `tool_executions.agent_run_id` was mandatory, so tool steps in workflows could not be recorded.
5. The Compose file pointed to configuration files and service folders that did not exist, and NATS had no authentication.
6. Queue correctness relies on PostgreSQL (a leased `jobs` table) instead of NATS. NATS carries events and wakes workers; if it fails the system slows down but loses no work.
7. LangGraph is optional (`AGENT_RUNTIME=langgraph`) and not in the default image. Both runtimes pass the acceptance tests.
