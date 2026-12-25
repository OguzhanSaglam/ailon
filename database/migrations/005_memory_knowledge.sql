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
