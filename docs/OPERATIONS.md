# Operations

**English** | [Türkçe](ISLETIM.md)

## Backup

```bash
./deploy/backup.sh                      # backups/ailon-<date>: database + files + checksums
15 * * * * cd /opt/ailon && ./deploy/backup.sh >> /var/log/ailon-backup.log 2>&1
```

`KEEP` sets how many backups are kept (48). Copy them to another machine and store `.env` separately. For a recovery point under 15 minutes this is not enough; set up PostgreSQL WAL archiving (pgBackRest).

## Restore

```bash
./deploy/restore.sh backups/ailon-20261225T120000Z --yes
```

This verifies the checksums first, then overwrites the current data. Rehearse it on an empty server every three months.

## Update

Take a backup, unpack the new version and run `./deploy/install.sh`. Migrations run before the application starts; if one fails, the new version does not start. The system refuses to start if an already applied migration file was changed.

## Scaling

| Symptom | Action |
|---|---|
| Capacity is full on the Infrastructure page and the queue grows | `docker compose up -d --scale agent-worker=4` |
| Slow document processing | `--scale document-worker=2` |
| Slow console | PostgreSQL memory (`PG_SHARED_BUFFERS`), then move to Kubernetes |

Measured on 2 cores with the database, API, worker and fake model on one machine: 1,000 runs submitted at once all completed, about 34 runs per second. In practice your model sets the pace. Use `tests/performance/load.py` in your own environment.

## Troubleshooting

| Symptom | Where to look |
|---|---|
| Agents do not respond | Is a worker listed on the Infrastructure page? `docker compose logs agent-worker` |
| The model cannot be reached | Models → Test connection. After three failures a provider is skipped for 30 seconds and the fallback is used |
| A tool call was denied | The trace shows which check refused it; see the Policies page |
| A tool cannot reach an address | External network permission or `INTERNAL_TOOL_HOSTS` |
| The widget does not open | The channel's allowed domains; include the port if there is one |
| Jobs that gave up | `SELECT kind, last_error FROM jobs WHERE status = 'dead'` |

Every API error carries a `request_id`; use the same ID to search the audit log.

## Security notes

- The `ailon_app` database role cannot bypass RLS and cannot change audit records or agent versions.
- Tool secrets are held only by reference: `local://` (AES-256-GCM store), `vault://mount/path/key` (pinned under `ailon/<organization id>/`) and `env://AILON_SECRET_*`.
- If a worker stops in the middle of an approved action, its outcome is unknown. The action is not repeated and is reported as unverified.
- Retention is set on the Settings page and does not apply to audit records.
