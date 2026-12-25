-- =====================================================================
-- 008_platform: çalışan platform için şartnamede eksik kalan tablolar
-- Kuyruk, kalıcı run state, trace span, kimlik bilgisi, API key, secret,
-- workflow sürümleri, evaluation dataset, alarm, outbox
-- =====================================================================

-- --- Kimlik -----------------------------------------------------------
CREATE TABLE user_credentials (
    user_id       UUID PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    password_hash TEXT NOT NULL,
    failed_count  INTEGER NOT NULL DEFAULT 0,
    locked_until  TIMESTAMPTZ,
    updated_at    TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE api_keys (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    project_id      UUID REFERENCES projects(id) ON DELETE CASCADE,
    name            VARCHAR(255) NOT NULL,
    key_prefix      VARCHAR(20) NOT NULL,
    key_hash        VARCHAR(128) NOT NULL UNIQUE,
    permissions     JSONB NOT NULL DEFAULT '[]',
    created_by      UUID REFERENCES users(id) ON DELETE SET NULL,
    expires_at      TIMESTAMPTZ,
    revoked_at      TIMESTAMPTZ,
    last_used_at    TIMESTAMPTZ,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Şifreli yerel kasa (local://ad). Vault yoksa kullanılır; düz metin saklanmaz.
CREATE TABLE secrets (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    name            VARCHAR(200) NOT NULL,
    ciphertext      BYTEA NOT NULL,
    created_by      UUID REFERENCES users(id) ON DELETE SET NULL,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (organization_id, name)
);

-- --- Execution plane --------------------------------------------------
CREATE TABLE jobs (
    id               UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id  UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    project_id       UUID NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    kind             VARCHAR(40) NOT NULL,
    ref_id           UUID,
    payload          JSONB NOT NULL DEFAULT '{}',
    concurrency_key  VARCHAR(200),
    status           VARCHAR(20) NOT NULL DEFAULT 'queued'
                     CHECK (status IN ('queued','running','done','dead')),
    priority         INTEGER NOT NULL DEFAULT 0,
    attempts         INTEGER NOT NULL DEFAULT 0,
    max_attempts     INTEGER NOT NULL DEFAULT 5,
    run_after        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    lease_token      UUID,
    lease_expires_at TIMESTAMPTZ,
    last_error       TEXT,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    finished_at      TIMESTAMPTZ
);
CREATE INDEX idx_jobs_ready ON jobs (kind, priority DESC, created_at) WHERE status = 'queued';
CREATE INDEX idx_jobs_leased ON jobs (lease_expires_at) WHERE status = 'running';
CREATE INDEX idx_jobs_ref ON jobs (ref_id);
-- Aynı anahtarla (ör. aynı konuşma) aynı anda tek iş çalışır
CREATE UNIQUE INDEX uq_jobs_concurrency ON jobs (concurrency_key)
    WHERE status = 'running' AND concurrency_key IS NOT NULL;

ALTER TABLE agent_runs
    ADD COLUMN state JSONB,                              -- resume için kalıcı durum
    ADD COLUMN metadata JSONB NOT NULL DEFAULT '{}',
    ADD COLUMN environment VARCHAR(30) NOT NULL DEFAULT 'production',
    ADD COLUMN idempotency_key VARCHAR(255),
    ADD COLUMN feedback JSONB,
    ADD COLUMN parent_run_id UUID REFERENCES agent_runs(id) ON DELETE SET NULL;
CREATE UNIQUE INDEX uq_agent_runs_idem ON agent_runs (agent_id, idempotency_key)
    WHERE idempotency_key IS NOT NULL;
CREATE INDEX idx_agent_runs_project_created ON agent_runs (project_id, created_at DESC);
CREATE INDEX idx_agent_runs_conversation ON agent_runs (conversation_id, created_at);

CREATE TABLE run_events (
    id         BIGSERIAL PRIMARY KEY,
    run_id     UUID NOT NULL REFERENCES agent_runs(id) ON DELETE CASCADE,
    project_id UUID NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    type       VARCHAR(60) NOT NULL,
    data       JSONB NOT NULL DEFAULT '{}',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX idx_run_events_run ON run_events (run_id, id);

CREATE TABLE trace_spans (
    span_id        VARCHAR(16) PRIMARY KEY,
    trace_id       VARCHAR(32) NOT NULL,
    parent_span_id VARCHAR(16),
    project_id     UUID NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    run_id         UUID,
    name           VARCHAR(200) NOT NULL,
    kind           VARCHAR(40) NOT NULL,
    status         VARCHAR(10) NOT NULL DEFAULT 'ok' CHECK (status IN ('ok','error')),
    attributes     JSONB NOT NULL DEFAULT '{}',
    started_at     TIMESTAMPTZ NOT NULL,
    ended_at       TIMESTAMPTZ NOT NULL,
    duration_ms    INTEGER NOT NULL
);
CREATE INDEX idx_spans_trace ON trace_spans (trace_id, started_at);
CREATE INDEX idx_spans_project ON trace_spans (project_id, started_at DESC);

-- Olay outbox'ı: iş verisiyle aynı transaction'da yazılır, sonra NATS ve webhook'a dağıtılır
CREATE TABLE events (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    project_id      UUID NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    type            VARCHAR(100) NOT NULL,
    trace_id        VARCHAR(128),
    data            JSONB NOT NULL DEFAULT '{}',
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    dispatched_at   TIMESTAMPTZ
);
CREATE INDEX idx_events_pending ON events (created_at) WHERE dispatched_at IS NULL;
CREATE INDEX idx_events_project ON events (project_id, created_at DESC);

CREATE TABLE workers (
    id         VARCHAR(120) PRIMARY KEY,
    kinds      JSONB NOT NULL,
    host       VARCHAR(255) NOT NULL,
    stats      JSONB NOT NULL DEFAULT '{}',
    started_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    last_seen  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- --- Konuşma ----------------------------------------------------------
CREATE UNIQUE INDEX uq_conversations_external ON conversations (channel_id, external_conversation_id)
    WHERE external_conversation_id IS NOT NULL;
-- Aynı webhook birden fazla gelirse mesaj bir kez kaydedilir
CREATE UNIQUE INDEX uq_messages_external ON messages (conversation_id, external_message_id)
    WHERE external_message_id IS NOT NULL;
ALTER TABLE channels ADD COLUMN public_key VARCHAR(64) UNIQUE;
ALTER TABLE channels ADD COLUMN last_error TEXT;

-- --- Tool / onay / workflow -------------------------------------------
-- Workflow'daki tool node'u bir agent run'a bağlı değildir
ALTER TABLE tool_executions ALTER COLUMN agent_run_id DROP NOT NULL;
ALTER TABLE tool_executions ADD COLUMN workflow_run_id UUID REFERENCES workflow_runs(id) ON DELETE CASCADE;
ALTER TABLE tool_executions ADD COLUMN requested_by UUID REFERENCES users(id) ON DELETE SET NULL;
ALTER TABLE tool_executions ADD CONSTRAINT chk_tool_exec_origin
    CHECK (agent_run_id IS NOT NULL OR workflow_run_id IS NOT NULL);
ALTER TABLE approvals ADD COLUMN workflow_run_id UUID REFERENCES workflow_runs(id) ON DELETE CASCADE;
ALTER TABLE approvals ADD COLUMN node_id VARCHAR(100);
ALTER TABLE approvals ADD COLUMN impact TEXT;
ALTER TABLE approvals ADD COLUMN result JSONB;

CREATE TABLE workflow_versions (
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    workflow_id UUID NOT NULL REFERENCES workflows(id) ON DELETE CASCADE,
    version     INTEGER NOT NULL,
    definition  JSONB NOT NULL,
    checksum    VARCHAR(128) NOT NULL,
    created_by  UUID REFERENCES users(id) ON DELETE SET NULL,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (workflow_id, version)
);
ALTER TABLE workflows ADD COLUMN published_version INTEGER;
ALTER TABLE workflow_runs ADD COLUMN version INTEGER;
ALTER TABLE workflow_runs ADD COLUMN step_mode BOOLEAN NOT NULL DEFAULT FALSE; -- debug: adım adım çalıştırma
ALTER TABLE workflow_runs ADD COLUMN trigger VARCHAR(30) NOT NULL DEFAULT 'manual';
ALTER TABLE workflow_node_runs ADD COLUMN attempts INTEGER NOT NULL DEFAULT 0;

CREATE TABLE workflow_triggers (
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id  UUID NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    workflow_id UUID NOT NULL REFERENCES workflows(id) ON DELETE CASCADE,
    kind        VARCHAR(20) NOT NULL CHECK (kind IN ('schedule','event')),
    cron        VARCHAR(120),
    event_type  VARCHAR(100),
    input       JSONB NOT NULL DEFAULT '{}',
    enabled     BOOLEAN NOT NULL DEFAULT TRUE,
    next_run_at TIMESTAMPTZ,
    last_run_at TIMESTAMPTZ,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CHECK ((kind = 'schedule' AND cron IS NOT NULL) OR (kind = 'event' AND event_type IS NOT NULL))
);

-- --- Bilgi tabanı -----------------------------------------------------
ALTER TABLE documents ADD COLUMN error TEXT;
ALTER TABLE document_chunks ADD COLUMN search_text TEXT;
CREATE INDEX idx_chunks_kb ON document_chunks (knowledge_base_id);
CREATE INDEX idx_chunks_fts ON document_chunks USING gin (to_tsvector('simple', coalesce(search_text, content)));
CREATE INDEX idx_embeddings_chunk ON embeddings (chunk_id);
CREATE INDEX idx_embeddings_memory ON embeddings (memory_record_id);

-- --- Evaluation -------------------------------------------------------
CREATE TABLE evaluation_datasets (
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id  UUID NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    name        VARCHAR(255) NOT NULL,
    description TEXT,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (project_id, name)
);
CREATE TABLE evaluation_cases (
    id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id    UUID NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    dataset_id    UUID NOT NULL REFERENCES evaluation_datasets(id) ON DELETE CASCADE,
    category      VARCHAR(40) NOT NULL DEFAULT 'quality'
                  CHECK (category IN ('quality','tool','rag','injection','authorization')),
    input         TEXT NOT NULL,
    expectations  JSONB NOT NULL DEFAULT '{}',
    source_run_id UUID REFERENCES agent_runs(id) ON DELETE SET NULL,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE TABLE evaluation_results (
    id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id    UUID NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    evaluation_id UUID NOT NULL REFERENCES evaluations(id) ON DELETE CASCADE,
    case_id       UUID REFERENCES evaluation_cases(id) ON DELETE SET NULL,
    agent_run_id  UUID REFERENCES agent_runs(id) ON DELETE SET NULL,
    category      VARCHAR(40) NOT NULL,
    input         TEXT NOT NULL,
    output        TEXT,
    passed        BOOLEAN NOT NULL,
    checks        JSONB NOT NULL DEFAULT '[]',
    latency_ms    INTEGER,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
ALTER TABLE evaluations ADD COLUMN dataset_id UUID REFERENCES evaluation_datasets(id) ON DELETE SET NULL;
ALTER TABLE evaluations ADD COLUMN error TEXT;

-- --- Alarm ------------------------------------------------------------
CREATE TABLE alert_rules (
    id             UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id     UUID NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    name           VARCHAR(255) NOT NULL,
    metric         VARCHAR(40) NOT NULL
                   CHECK (metric IN ('error_rate','model_down','queue_depth','approval_age','avg_latency_ms','tool_error_rate')),
    threshold      NUMERIC NOT NULL,
    window_minutes INTEGER NOT NULL DEFAULT 15,
    severity       VARCHAR(20) NOT NULL DEFAULT 'warning' CHECK (severity IN ('info','warning','critical')),
    enabled        BOOLEAN NOT NULL DEFAULT TRUE,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE TABLE alerts (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id      UUID NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    rule_id         UUID REFERENCES alert_rules(id) ON DELETE SET NULL,
    severity        VARCHAR(20) NOT NULL,
    title           VARCHAR(255) NOT NULL,
    detail          TEXT,
    status          VARCHAR(20) NOT NULL DEFAULT 'firing' CHECK (status IN ('firing','acknowledged','resolved')),
    value           NUMERIC,
    acknowledged_by UUID REFERENCES users(id) ON DELETE SET NULL,
    fired_at        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    resolved_at     TIMESTAMPTZ
);
CREATE UNIQUE INDEX uq_alerts_open ON alerts (rule_id) WHERE status <> 'resolved';

-- Demo sistemleri (IT Service Desk senaryosundaki örnek entegrasyonların verisi)
CREATE TABLE demo_resources (
    project_id UUID NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    kind       VARCHAR(40) NOT NULL,
    key        VARCHAR(200) NOT NULL,
    data       JSONB NOT NULL,
    PRIMARY KEY (project_id, kind, key)
);

ALTER TABLE model_providers ADD COLUMN health JSONB NOT NULL DEFAULT '{}';
CREATE INDEX idx_deployments_agent ON deployments (agent_id, environment, status);
CREATE INDEX idx_webhook_deliveries ON webhook_deliveries (endpoint_id, created_at DESC);
CREATE UNIQUE INDEX uq_webhook_event ON webhook_deliveries (endpoint_id, event_id);
CREATE INDEX idx_notifications_user ON notifications (project_id, created_at DESC);

-- Agent sürümleri değiştirilemez: UPDATE veritabanında reddedilir
CREATE FUNCTION fn_reject_update() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN RAISE EXCEPTION '% kayıtları değiştirilemez', TG_TABLE_NAME USING ERRCODE = '42501'; END; $$;
CREATE TRIGGER trg_agent_versions_immutable BEFORE UPDATE OF version_number, instructions, model_config,
    memory_config, tool_config, knowledge_config, limits, definition, checksum ON agent_versions
    FOR EACH ROW EXECUTE FUNCTION fn_reject_update();
CREATE TRIGGER trg_workflow_versions_immutable BEFORE UPDATE OF version, definition, checksum ON workflow_versions
    FOR EACH ROW EXECUTE FUNCTION fn_reject_update();
