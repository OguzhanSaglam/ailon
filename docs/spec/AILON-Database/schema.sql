-- =====================================================================
-- AILON — PostgreSQL Database Specification (DDL)
-- PostgreSQL 15+ · pgvector extension · UUID PK'lar · UTC TIMESTAMPTZ
-- Migration sırası: 001_extensions → 002_core → 003_agents → 004_runtime
--                   → 005_memory_knowledge → 006_governance → 007_indexes_rls
-- =====================================================================

CREATE EXTENSION IF NOT EXISTS pgcrypto;
CREATE EXTENSION IF NOT EXISTS vector;

-- Ortak yardımcı: updated_at otomatik güncelleme
CREATE OR REPLACE FUNCTION fn_set_updated_at() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN NEW.updated_at := NOW(); RETURN NEW; END; $$;

-- ---------------------------------------------------------------------
-- 002_core: Organizations, Projects, Users, Roles
-- ---------------------------------------------------------------------
CREATE TABLE organizations (
    id         UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name       VARCHAR(255) NOT NULL,
    slug       VARCHAR(120) UNIQUE NOT NULL,
    status     VARCHAR(30)  NOT NULL DEFAULT 'active'
               CHECK (status IN ('active','suspended','archived')),
    settings   JSONB NOT NULL DEFAULT '{}',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE projects (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    name            VARCHAR(255) NOT NULL,
    slug            VARCHAR(120) NOT NULL,
    description     TEXT,
    status          VARCHAR(30) NOT NULL DEFAULT 'active'
                    CHECK (status IN ('active','archived')),
    settings        JSONB NOT NULL DEFAULT '{}',
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (organization_id, slug)
);

CREATE TABLE users (
    id                 UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id    UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    external_subject   VARCHAR(255),
    email              VARCHAR(320) NOT NULL,
    display_name       VARCHAR(255),
    status             VARCHAR(30) NOT NULL DEFAULT 'active'
                       CHECK (status IN ('active','invited','disabled')),
    last_login_at      TIMESTAMPTZ,
    created_at         TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at         TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (organization_id, email)
);

CREATE TABLE roles (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id UUID REFERENCES organizations(id) ON DELETE CASCADE, -- NULL = sistem rolü
    name            VARCHAR(100) NOT NULL,
    scope           VARCHAR(20) NOT NULL DEFAULT 'organization'
                    CHECK (scope IN ('system','organization','project')),
    permissions     JSONB NOT NULL DEFAULT '[]',
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (organization_id, name)
);

CREATE TABLE user_roles (
    user_id    UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    role_id    UUID NOT NULL REFERENCES roles(id) ON DELETE CASCADE,
    project_id UUID REFERENCES projects(id) ON DELETE CASCADE, -- NULL = org geneli
    granted_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (user_id, role_id, project_id)
);
-- Not: NULL project_id için partial unique index ayrıca:
CREATE UNIQUE INDEX uq_user_roles_org_wide
    ON user_roles (user_id, role_id) WHERE project_id IS NULL;

-- ---------------------------------------------------------------------
-- 003_agents: Agents, Versions, Deployments, Models
-- ---------------------------------------------------------------------
CREATE TABLE agents (
    id                UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id        UUID NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    organization_id   UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    name              VARCHAR(255) NOT NULL,
    description       TEXT,
    agent_type        VARCHAR(50) NOT NULL DEFAULT 'conversational'
                      CHECK (agent_type IN ('conversational','task','workflow','multi_agent')),
    status            VARCHAR(30) NOT NULL DEFAULT 'draft'
                      CHECK (status IN ('draft','testing','active','paused','archived')),
    active_version_id UUID, -- FK aşağıda agent_versions sonrası eklenir (deferred)
    created_by        UUID REFERENCES users(id),
    created_at        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at        TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE agent_versions (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    agent_id        UUID NOT NULL REFERENCES agents(id) ON DELETE CASCADE,
    version_number  INTEGER NOT NULL,
    instructions    TEXT NOT NULL,
    model_config    JSONB NOT NULL,
    memory_config   JSONB NOT NULL DEFAULT '{}',
    tool_config     JSONB NOT NULL DEFAULT '[]',
    knowledge_config JSONB NOT NULL DEFAULT '[]',
    limits          JSONB NOT NULL DEFAULT '{}',
    definition      JSONB NOT NULL,           -- immutable tam tanım (JSON Schema ile doğrulanır)
    checksum        VARCHAR(128) NOT NULL,    -- SHA-256(definition)
    created_by      UUID REFERENCES users(id),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (agent_id, version_number),
    UNIQUE (agent_id, checksum)
);

ALTER TABLE agents ADD CONSTRAINT fk_agents_active_version
    FOREIGN KEY (active_version_id) REFERENCES agent_versions(id);

CREATE TABLE deployments (
    id               UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id       UUID NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    agent_id         UUID NOT NULL REFERENCES agents(id) ON DELETE CASCADE,
    agent_version_id UUID NOT NULL REFERENCES agent_versions(id),
    environment      VARCHAR(30) NOT NULL CHECK (environment IN ('dev','staging','production')),
    status           VARCHAR(30) NOT NULL DEFAULT 'pending'
                     CHECK (status IN ('pending','deploying','active','failed','rolled_back','disabled')),
    strategy         VARCHAR(30) NOT NULL DEFAULT 'rolling'
                     CHECK (strategy IN ('rolling','blue_green','canary')),
    replicas         INTEGER NOT NULL DEFAULT 1 CHECK (replicas >= 0),
    runtime_config   JSONB NOT NULL DEFAULT '{}',
    deployed_by      UUID REFERENCES users(id),
    deployed_at      TIMESTAMPTZ,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE model_providers (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id      UUID NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    name            VARCHAR(255) NOT NULL,
    provider_type   VARCHAR(50) NOT NULL
                    CHECK (provider_type IN ('openai_compatible','vllm','ollama','llama_cpp','custom')),
    endpoint        TEXT,
    secret_reference VARCHAR(255),  -- Vault referansı; plaintext API key YOK
    status          VARCHAR(30) NOT NULL DEFAULT 'active',
    config          JSONB NOT NULL DEFAULT '{}',
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE model_catalog (
    id             UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    provider_id    UUID NOT NULL REFERENCES model_providers(id) ON DELETE CASCADE,
    model_name     VARCHAR(255) NOT NULL,
    capabilities   JSONB NOT NULL DEFAULT '{}',
    context_limit  INTEGER,
    pricing_config JSONB NOT NULL DEFAULT '{}',
    status         VARCHAR(30) NOT NULL DEFAULT 'active',
    UNIQUE (provider_id, model_name)
);

-- ---------------------------------------------------------------------
-- 004_runtime: Channels, Conversations, Messages, Runs, Tools, Workflows
-- ---------------------------------------------------------------------
CREATE TABLE channels (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id      UUID NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    agent_id        UUID REFERENCES agents(id) ON DELETE SET NULL,
    channel_type    VARCHAR(50) NOT NULL
                    CHECK (channel_type IN ('website','telegram','whatsapp','rest_api','websocket','mobile','teams','slack','email')),
    name            VARCHAR(255) NOT NULL,
    status          VARCHAR(30) NOT NULL DEFAULT 'inactive'
                    CHECK (status IN ('inactive','connecting','active','error')),
    config          JSONB NOT NULL DEFAULT '{}',
    secret_reference VARCHAR(255),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE conversations (
    id                      UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id              UUID NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    channel_id              UUID NOT NULL REFERENCES channels(id) ON DELETE CASCADE,
    agent_id                UUID REFERENCES agents(id) ON DELETE SET NULL,
    external_user_id        VARCHAR(255),
    external_conversation_id VARCHAR(255),
    status                  VARCHAR(30) NOT NULL DEFAULT 'open'
                            CHECK (status IN ('open','waiting_human','resolved','closed')),
    assigned_user_id        UUID REFERENCES users(id) ON DELETE SET NULL,
    priority                VARCHAR(20) NOT NULL DEFAULT 'normal'
                            CHECK (priority IN ('low','normal','high','urgent')),
    tags                    JSONB NOT NULL DEFAULT '[]',
    summary                 TEXT,
    metadata                JSONB NOT NULL DEFAULT '{}',
    created_at              TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at              TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE messages (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    conversation_id     UUID NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    direction           VARCHAR(20) NOT NULL CHECK (direction IN ('inbound','outbound')),
    sender_type         VARCHAR(30) NOT NULL
                        CHECK (sender_type IN ('user','agent','human','system')),
    sender_id           UUID REFERENCES users(id) ON DELETE SET NULL,
    agent_run_id        UUID, -- FK agent_runs sonrası
    content_type        VARCHAR(30) NOT NULL DEFAULT 'text'
                        CHECK (content_type IN ('text','image','file','audio','rich')),
    content             JSONB NOT NULL,
    external_message_id VARCHAR(255),
    delivery_status     VARCHAR(30) CHECK (delivery_status IN ('sent','delivered','read','failed')),
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE agent_runs (
    id               UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id       UUID NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    agent_id         UUID NOT NULL REFERENCES agents(id) ON DELETE CASCADE,
    agent_version_id UUID NOT NULL REFERENCES agent_versions(id),
    conversation_id  UUID REFERENCES conversations(id) ON DELETE SET NULL,
    workflow_run_id  UUID, -- FK workflow_runs sonrası
    status           VARCHAR(30) NOT NULL
                     CHECK (status IN ('created','queued','running','waiting','completed','failed','cancelled','timed_out')),
    input            JSONB,
    output           JSONB,
    error            JSONB,
    trace_id         VARCHAR(128),
    model_provider_id UUID REFERENCES model_providers(id) ON DELETE SET NULL,
    model_name       VARCHAR(255),
    input_tokens     INTEGER,
    output_tokens    INTEGER,
    cost_usd         NUMERIC(12,6),
    started_at       TIMESTAMPTZ,
    completed_at     TIMESTAMPTZ,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

ALTER TABLE messages ADD CONSTRAINT fk_messages_agent_run
    FOREIGN KEY (agent_run_id) REFERENCES agent_runs(id) ON DELETE SET NULL;

CREATE TABLE tools (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id      UUID NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    name            VARCHAR(255) NOT NULL,
    description     TEXT,
    tool_type       VARCHAR(30) NOT NULL DEFAULT 'function'
                    CHECK (tool_type IN ('function','api','database','mcp','code')),
    input_schema    JSONB NOT NULL,
    output_schema   JSONB,
    execution_config JSONB NOT NULL DEFAULT '{}', -- timeout_seconds, retry_count, rate_limit
    permissions     JSONB NOT NULL DEFAULT '[]',
    approval_required BOOLEAN NOT NULL DEFAULT FALSE,
    secret_reference VARCHAR(255),
    status          VARCHAR(30) NOT NULL DEFAULT 'active',
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (project_id, name)
);

CREATE TABLE agent_tools (
    agent_id UUID NOT NULL REFERENCES agents(id) ON DELETE CASCADE,
    tool_id  UUID NOT NULL REFERENCES tools(id) ON DELETE CASCADE,
    PRIMARY KEY (agent_id, tool_id)
);

CREATE TABLE tool_executions (
    id               UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id       UUID NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    agent_run_id     UUID NOT NULL REFERENCES agent_runs(id) ON DELETE CASCADE,
    tool_id          UUID NOT NULL REFERENCES tools(id) ON DELETE CASCADE,
    status           VARCHAR(30) NOT NULL
                     CHECK (status IN ('pending','waiting_approval','running','completed','failed','denied','timed_out')),
    input_redacted   JSONB,
    output_redacted  JSONB,
    error            JSONB,
    idempotency_key  VARCHAR(255),
    duration_ms      INTEGER,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    completed_at     TIMESTAMPTZ
);
CREATE UNIQUE INDEX uq_tool_exec_idempotency
    ON tool_executions (project_id, tool_id, idempotency_key)
    WHERE idempotency_key IS NOT NULL;

CREATE TABLE workflows (
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id  UUID NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    name        VARCHAR(255) NOT NULL,
    description TEXT,
    definition  JSONB NOT NULL, -- workflow schema (nodes/edges)
    version     INTEGER NOT NULL DEFAULT 1,
    status      VARCHAR(30) NOT NULL DEFAULT 'draft'
                CHECK (status IN ('draft','active','paused','archived')),
    created_by  UUID REFERENCES users(id),
    created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE workflow_runs (
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    workflow_id UUID NOT NULL REFERENCES workflows(id) ON DELETE CASCADE,
    project_id  UUID NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    status      VARCHAR(30) NOT NULL
                CHECK (status IN ('created','queued','running','waiting','completed','failed','cancelled','timed_out')),
    input       JSONB,
    output      JSONB,
    error       JSONB,
    trace_id    VARCHAR(128),
    started_at  TIMESTAMPTZ,
    completed_at TIMESTAMPTZ,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

ALTER TABLE agent_runs ADD CONSTRAINT fk_agent_runs_workflow_run
    FOREIGN KEY (workflow_run_id) REFERENCES workflow_runs(id) ON DELETE SET NULL;

CREATE TABLE workflow_node_runs (
    id             UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    workflow_run_id UUID NOT NULL REFERENCES workflow_runs(id) ON DELETE CASCADE,
    node_id        VARCHAR(100) NOT NULL,
    node_type      VARCHAR(50) NOT NULL,
    status         VARCHAR(30) NOT NULL,
    input          JSONB,
    output         JSONB,
    error          JSONB,
    agent_run_id   UUID REFERENCES agent_runs(id) ON DELETE SET NULL,
    started_at     TIMESTAMPTZ,
    completed_at   TIMESTAMPTZ,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (workflow_run_id, node_id)
);

-- ---------------------------------------------------------------------
-- 005_memory_knowledge: Knowledge bases, documents, chunks, embeddings, memory
-- ---------------------------------------------------------------------
CREATE TABLE knowledge_bases (
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id  UUID NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    name        VARCHAR(255) NOT NULL,
    description TEXT,
    settings    JSONB NOT NULL DEFAULT '{}',
    status      VARCHAR(30) NOT NULL DEFAULT 'active',
    created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE documents (
    id                UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    knowledge_base_id UUID NOT NULL REFERENCES knowledge_bases(id) ON DELETE CASCADE,
    filename          VARCHAR(500) NOT NULL,
    object_key        TEXT NOT NULL, -- MinIO/S3 key (tenant prefix'li)
    mime_type         VARCHAR(150),
    checksum          VARCHAR(128),
    size_bytes        BIGINT,
    processing_status VARCHAR(30) NOT NULL DEFAULT 'pending'
                      CHECK (processing_status IN ('pending','parsing','chunking','embedding','ready','failed')),
    metadata          JSONB NOT NULL DEFAULT '{}',
    created_at        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at        TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE document_chunks (
    id           UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    document_id  UUID NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    knowledge_base_id UUID NOT NULL REFERENCES knowledge_bases(id) ON DELETE CASCADE,
    project_id   UUID NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    chunk_index  INTEGER NOT NULL,
    content      TEXT NOT NULL,
    metadata     JSONB NOT NULL DEFAULT '{}',
    created_at   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (document_id, chunk_index)
);

-- Embedding'ler ayrı tabloda: model/dimension değişimi ve re-embed kolaylaşır
CREATE TABLE embeddings (
    id             UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    chunk_id       UUID REFERENCES document_chunks(id) ON DELETE CASCADE,
    memory_record_id UUID, -- FK memory_records sonrası
    project_id     UUID NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    embedding_model VARCHAR(100) NOT NULL,
    dimension      INTEGER NOT NULL,
    embedding      vector(1536) NOT NULL, -- model boyutuna göre migration ile değişir
    created_at     TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CHECK (chunk_id IS NOT NULL OR memory_record_id IS NOT NULL)
);

CREATE TABLE memory_records (
    id             UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id     UUID NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    organization_id UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    agent_id       UUID REFERENCES agents(id) ON DELETE SET NULL,
    conversation_id UUID REFERENCES conversations(id) ON DELETE SET NULL,
    owner_user_id  UUID REFERENCES users(id) ON DELETE SET NULL,
    memory_type    VARCHAR(50) NOT NULL
                   CHECK (memory_type IN ('working','episodic','semantic','procedural','temporal','entity','shared')),
    content        JSONB NOT NULL,
    source_reference JSONB,
    confidence     NUMERIC(5,4) CHECK (confidence BETWEEN 0 AND 1),
    verification_status VARCHAR(30) NOT NULL DEFAULT 'unverified'
                        CHECK (verification_status IN ('unverified','verified','rejected')),
    expires_at     TIMESTAMPTZ,
    access_policy  JSONB NOT NULL DEFAULT '{}',
    created_at     TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at     TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

ALTER TABLE embeddings ADD CONSTRAINT fk_embeddings_memory
    FOREIGN KEY (memory_record_id) REFERENCES memory_records(id) ON DELETE CASCADE;

CREATE TABLE agent_knowledge_bases (
    agent_id UUID NOT NULL REFERENCES agents(id) ON DELETE CASCADE,
    knowledge_base_id UUID NOT NULL REFERENCES knowledge_bases(id) ON DELETE CASCADE,
    PRIMARY KEY (agent_id, knowledge_base_id)
);

-- ---------------------------------------------------------------------
-- 006_governance: Policies, Approvals, Audit, Evaluations, Usage, Notifications
-- ---------------------------------------------------------------------
CREATE TABLE policies (
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id  UUID NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    agent_id    UUID REFERENCES agents(id) ON DELETE CASCADE, -- NULL = proje geneli
    name        VARCHAR(255) NOT NULL,
    definition  JSONB NOT NULL, -- allowlist/denylist, approval listesi, egress
    status      VARCHAR(30) NOT NULL DEFAULT 'active',
    created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE approvals (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id          UUID NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    agent_run_id        UUID REFERENCES agent_runs(id) ON DELETE CASCADE,
    tool_execution_id   UUID REFERENCES tool_executions(id) ON DELETE SET NULL,
    requested_action    JSONB NOT NULL,
    action_checksum     VARCHAR(128) NOT NULL, -- parametre değişirse onay geçersiz
    status              VARCHAR(30) NOT NULL DEFAULT 'pending'
                        CHECK (status IN ('pending','approved','rejected','expired')),
    requested_by_agent_id UUID REFERENCES agents(id) ON DELETE SET NULL,
    decided_by          UUID REFERENCES users(id) ON DELETE SET NULL,
    decision_comment    TEXT,
    decided_at          TIMESTAMPTZ,
    expires_at          TIMESTAMPTZ,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE audit_logs (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    project_id      UUID REFERENCES projects(id) ON DELETE SET NULL,
    actor_type      VARCHAR(30) NOT NULL CHECK (actor_type IN ('user','agent','system','service')),
    actor_id        UUID,
    action          VARCHAR(150) NOT NULL,
    resource_type   VARCHAR(100) NOT NULL,
    resource_id     UUID,
    result          VARCHAR(30) NOT NULL CHECK (result IN ('success','failure','denied')),
    request_id      VARCHAR(128),
    ip_address      INET,
    metadata        JSONB NOT NULL DEFAULT '{}',
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
-- Audit tablosu uygulama kullanıcısına INSERT-only: UPDATE/DELETE yok (bkz. RLS bölümü)

CREATE TABLE evaluations (
    id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id    UUID NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    agent_id      UUID REFERENCES agents(id) ON DELETE CASCADE,
    agent_version_id UUID REFERENCES agent_versions(id) ON DELETE SET NULL,
    dataset_ref   VARCHAR(500),
    status        VARCHAR(30) NOT NULL DEFAULT 'pending'
                  CHECK (status IN ('pending','running','completed','failed')),
    metrics       JSONB NOT NULL DEFAULT '{}',
    created_at    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    completed_at  TIMESTAMPTZ
);

CREATE TABLE usage_events (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id      UUID NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    agent_id        UUID REFERENCES agents(id) ON DELETE SET NULL,
    agent_run_id    UUID REFERENCES agent_runs(id) ON DELETE SET NULL,
    provider_id     UUID REFERENCES model_providers(id) ON DELETE SET NULL,
    model_name      VARCHAR(255),
    input_tokens    INTEGER NOT NULL DEFAULT 0,
    output_tokens   INTEGER NOT NULL DEFAULT 0,
    cost            NUMERIC(12,6) NOT NULL DEFAULT 0,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE notifications (
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id  UUID REFERENCES projects(id) ON DELETE CASCADE,
    user_id     UUID REFERENCES users(id) ON DELETE CASCADE,
    type        VARCHAR(50) NOT NULL,
    title       VARCHAR(255) NOT NULL,
    body        TEXT,
    payload     JSONB NOT NULL DEFAULT '{}',
    read_at     TIMESTAMPTZ,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE webhook_endpoints (
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id  UUID NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    url         TEXT NOT NULL,
    events      JSONB NOT NULL DEFAULT '[]',
    secret_reference VARCHAR(255),
    status      VARCHAR(30) NOT NULL DEFAULT 'active',
    created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE webhook_deliveries (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    endpoint_id     UUID NOT NULL REFERENCES webhook_endpoints(id) ON DELETE CASCADE,
    event_id        VARCHAR(128) NOT NULL,
    event_type      VARCHAR(100) NOT NULL,
    payload         JSONB NOT NULL,
    status          VARCHAR(30) NOT NULL DEFAULT 'pending'
                    CHECK (status IN ('pending','delivered','failed')),
    attempts        INTEGER NOT NULL DEFAULT 0,
    last_error      TEXT,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    delivered_at    TIMESTAMPTZ
);

-- ---------------------------------------------------------------------
-- 007_indexes_rls: İndeksler, trigger'lar, Row-Level Security
-- ---------------------------------------------------------------------
CREATE INDEX idx_projects_org ON projects(organization_id);
CREATE INDEX idx_agents_project_status ON agents(project_id, status);
CREATE INDEX idx_agent_runs_agent_created ON agent_runs(agent_id, created_at DESC);
CREATE INDEX idx_agent_runs_project_status ON agent_runs(project_id, status);
CREATE INDEX idx_agent_runs_trace ON agent_runs(trace_id) WHERE trace_id IS NOT NULL;
CREATE INDEX idx_conversations_project_status ON conversations(project_id, status, updated_at DESC);
CREATE INDEX idx_messages_conversation_created ON messages(conversation_id, created_at);
CREATE INDEX idx_tool_executions_run ON tool_executions(agent_run_id, created_at);
CREATE INDEX idx_workflow_runs_workflow_created ON workflow_runs(workflow_id, created_at DESC);
CREATE INDEX idx_approvals_project_status ON approvals(project_id, status, created_at DESC);
CREATE INDEX idx_audit_logs_org_created ON audit_logs(organization_id, created_at DESC);
CREATE INDEX idx_audit_logs_resource ON audit_logs(resource_type, resource_id);
CREATE INDEX idx_memory_project_type ON memory_records(project_id, memory_type, created_at DESC);
CREATE INDEX idx_usage_events_project_created ON usage_events(project_id, created_at DESC);

-- pgvector HNSW indeksi (cosine). Boyut modele göre migration ile güncellenir.
CREATE INDEX idx_embeddings_project_hnsw
    ON embeddings USING hnsw (embedding vector_cosine_ops)
    WITH (m = 16, ef_construction = 64);

-- updated_at trigger'ları
CREATE TRIGGER trg_organizations_updated BEFORE UPDATE ON organizations
    FOR EACH ROW EXECUTE FUNCTION fn_set_updated_at();
CREATE TRIGGER trg_projects_updated BEFORE UPDATE ON projects
    FOR EACH ROW EXECUTE FUNCTION fn_set_updated_at();
CREATE TRIGGER trg_users_updated BEFORE UPDATE ON users
    FOR EACH ROW EXECUTE FUNCTION fn_set_updated_at();
CREATE TRIGGER trg_agents_updated BEFORE UPDATE ON agents
    FOR EACH ROW EXECUTE FUNCTION fn_set_updated_at();
CREATE TRIGGER trg_model_providers_updated BEFORE UPDATE ON model_providers
    FOR EACH ROW EXECUTE FUNCTION fn_set_updated_at();
CREATE TRIGGER trg_channels_updated BEFORE UPDATE ON channels
    FOR EACH ROW EXECUTE FUNCTION fn_set_updated_at();
CREATE TRIGGER trg_conversations_updated BEFORE UPDATE ON conversations
    FOR EACH ROW EXECUTE FUNCTION fn_set_updated_at();
CREATE TRIGGER trg_tools_updated BEFORE UPDATE ON tools
    FOR EACH ROW EXECUTE FUNCTION fn_set_updated_at();
CREATE TRIGGER trg_workflows_updated BEFORE UPDATE ON workflows
    FOR EACH ROW EXECUTE FUNCTION fn_set_updated_at();
CREATE TRIGGER trg_documents_updated BEFORE UPDATE ON documents
    FOR EACH ROW EXECUTE FUNCTION fn_set_updated_at();
CREATE TRIGGER trg_memory_records_updated BEFORE UPDATE ON memory_records
    FOR EACH ROW EXECUTE FUNCTION fn_set_updated_at();

-- ---------------------------------------------------------------------
-- Row-Level Security: tenant izolasyonu veritabanı seviyesinde
-- Uygulama her istekte: SET app.current_organization_id / app.current_project_id
-- ---------------------------------------------------------------------
CREATE OR REPLACE FUNCTION fn_current_org() RETURNS uuid
LANGUAGE sql STABLE AS $$
    SELECT NULLIF(current_setting('app.current_organization_id', true), '')::uuid $$;
CREATE OR REPLACE FUNCTION fn_current_project() RETURNS uuid
LANGUAGE sql STABLE AS $$
    SELECT NULLIF(current_setting('app.current_project_id', true), '')::uuid $$;

ALTER TABLE projects ENABLE ROW LEVEL SECURITY;
ALTER TABLE users ENABLE ROW LEVEL SECURITY;
ALTER TABLE agents ENABLE ROW LEVEL SECURITY;
ALTER TABLE agent_versions ENABLE ROW LEVEL SECURITY;
ALTER TABLE deployments ENABLE ROW LEVEL SECURITY;
ALTER TABLE model_providers ENABLE ROW LEVEL SECURITY;
ALTER TABLE channels ENABLE ROW LEVEL SECURITY;
ALTER TABLE conversations ENABLE ROW LEVEL SECURITY;
ALTER TABLE messages ENABLE ROW LEVEL SECURITY;
ALTER TABLE agent_runs ENABLE ROW LEVEL SECURITY;
ALTER TABLE tools ENABLE ROW LEVEL SECURITY;
ALTER TABLE tool_executions ENABLE ROW LEVEL SECURITY;
ALTER TABLE workflows ENABLE ROW LEVEL SECURITY;
ALTER TABLE workflow_runs ENABLE ROW LEVEL SECURITY;
ALTER TABLE knowledge_bases ENABLE ROW LEVEL SECURITY;
ALTER TABLE documents ENABLE ROW LEVEL SECURITY;
ALTER TABLE document_chunks ENABLE ROW LEVEL SECURITY;
ALTER TABLE embeddings ENABLE ROW LEVEL SECURITY;
ALTER TABLE memory_records ENABLE ROW LEVEL SECURITY;
ALTER TABLE approvals ENABLE ROW LEVEL SECURITY;
ALTER TABLE audit_logs ENABLE ROW LEVEL SECURITY;
ALTER TABLE evaluations ENABLE ROW LEVEL SECURITY;
ALTER TABLE usage_events ENABLE ROW LEVEL SECURITY;

-- Proje bazlı tablolar: proje üzerinden org'a bağlanır (örnek desen; her tabloya uyarlanır)
CREATE POLICY p_projects_tenant ON projects
    USING (organization_id = fn_current_org())
    WITH CHECK (organization_id = fn_current_org());

CREATE POLICY p_agents_tenant ON agents
    USING (organization_id = fn_current_org())
    WITH CHECK (organization_id = fn_current_org());

CREATE POLICY p_agent_runs_tenant ON agent_runs
    USING (project_id IN (SELECT id FROM projects WHERE organization_id = fn_current_org()))
    WITH CHECK (project_id IN (SELECT id FROM projects WHERE organization_id = fn_current_org()));

-- Audit: uygulama rolü yalnızca INSERT + SELECT (UPDATE/DELETE yok)
CREATE POLICY p_audit_insert ON audit_logs FOR INSERT WITH CHECK (organization_id = fn_current_org());
CREATE POLICY p_audit_select ON audit_logs FOR SELECT USING (organization_id = fn_current_org());
REVOKE UPDATE, DELETE ON audit_logs FROM ailon_app;

-- Notlar:
-- 1) Servis rolü (migration/seed) RLS'i bypass eder; uygulama rolü (ailon_app) bypass EDEMEZ.
-- 2) Vector search sorgularında ek olarak project_id metadata filtresi zorunlu.
-- 3) Cache key deseni: {org_id}:{project_id}:{resource}:{id}
-- 4) Object storage prefix deseni: {org_id}/{project_id}/...
