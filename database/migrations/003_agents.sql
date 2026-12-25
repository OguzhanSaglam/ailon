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
