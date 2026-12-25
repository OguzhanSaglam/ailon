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
