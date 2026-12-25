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

-- RLS policy'leri 009_rls.sql içinde bütün tablolar için tanımlanır.
