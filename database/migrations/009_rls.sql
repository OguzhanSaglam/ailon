-- =====================================================================
-- 009_rls: tenant izolasyonu. Uygulama rolü ailon_app tablo sahibi değildir
-- ve RLS'i bypass edemez. Tenant bağlamı yoksa hiçbir satır görünmez.
-- =====================================================================
ALTER TABLE organizations ENABLE ROW LEVEL SECURITY;
CREATE POLICY p_tenant ON organizations USING (id = fn_current_org()) WITH CHECK (id = fn_current_org());

DO $$
DECLARE t text;
BEGIN
  -- organization_id taşıyan tablolar
  FOREACH t IN ARRAY ARRAY['projects','users','agents','memory_records','api_keys','secrets','jobs','events'] LOOP
    EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
    EXECUTE format('CREATE POLICY p_tenant ON %I USING (organization_id = fn_current_org()) WITH CHECK (organization_id = fn_current_org())', t);
  END LOOP;
  -- project_id üzerinden bağlanan tablolar (projects üzerindeki RLS alt sorguyu da kısıtlar)
  FOREACH t IN ARRAY ARRAY['deployments','model_providers','channels','conversations','agent_runs','tools','tool_executions',
      'workflows','workflow_runs','workflow_triggers','knowledge_bases','document_chunks','embeddings','policies','approvals',
      'evaluations','evaluation_datasets','evaluation_cases','evaluation_results','usage_events','notifications','webhook_endpoints',
      'run_events','trace_spans','alert_rules','alerts','demo_resources'] LOOP
    EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
    EXECUTE format('CREATE POLICY p_tenant ON %I USING (project_id IN (SELECT id FROM projects WHERE organization_id = fn_current_org()))
                    WITH CHECK (project_id IN (SELECT id FROM projects WHERE organization_id = fn_current_org()))', t);
  END LOOP;
END $$;

-- Üst kayıt üzerinden bağlanan tablolar
DO $$
DECLARE r record;
BEGIN
  FOR r IN SELECT * FROM (VALUES
      ('agent_versions','agent_id','agents'), ('messages','conversation_id','conversations'),
      ('model_catalog','provider_id','model_providers'), ('agent_tools','agent_id','agents'),
      ('agent_knowledge_bases','agent_id','agents'), ('workflow_node_runs','workflow_run_id','workflow_runs'),
      ('workflow_versions','workflow_id','workflows'), ('documents','knowledge_base_id','knowledge_bases'),
      ('webhook_deliveries','endpoint_id','webhook_endpoints'), ('user_roles','user_id','users'),
      ('user_credentials','user_id','users')) AS x(tbl, col, parent) LOOP
    EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', r.tbl);
    EXECUTE format('CREATE POLICY p_tenant ON %I USING (EXISTS (SELECT 1 FROM %I p WHERE p.id = %I.%I))
                    WITH CHECK (EXISTS (SELECT 1 FROM %I p WHERE p.id = %I.%I))',
                   r.tbl, r.parent, r.tbl, r.col, r.parent, r.tbl, r.col);
  END LOOP;
END $$;

-- Sistem rolleri herkese okunur, yalnızca kuruma ait roller yazılabilir
ALTER TABLE roles ENABLE ROW LEVEL SECURITY;
CREATE POLICY p_roles_read ON roles FOR SELECT USING (organization_id IS NULL OR organization_id = fn_current_org());
CREATE POLICY p_roles_write ON roles FOR INSERT WITH CHECK (organization_id = fn_current_org());
CREATE POLICY p_roles_update ON roles FOR UPDATE USING (organization_id = fn_current_org());
CREATE POLICY p_roles_delete ON roles FOR DELETE USING (organization_id = fn_current_org());

-- Audit: yalnızca INSERT + SELECT
ALTER TABLE audit_logs ENABLE ROW LEVEL SECURITY;
CREATE POLICY p_audit_insert ON audit_logs FOR INSERT WITH CHECK (organization_id = fn_current_org());
CREATE POLICY p_audit_select ON audit_logs FOR SELECT USING (organization_id = fn_current_org());

GRANT USAGE ON SCHEMA public TO ailon_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO ailon_app;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO ailon_app;
REVOKE UPDATE, DELETE, TRUNCATE ON audit_logs FROM ailon_app;
REVOKE UPDATE ON agent_versions, workflow_versions FROM ailon_app;

-- ---------------------------------------------------------------------
-- Tenant bağlamı kurulmadan önce gereken dar kapsamlı işlemler.
-- SECURITY DEFINER: yalnızca gereken alanı döndürür.
-- ---------------------------------------------------------------------
CREATE FUNCTION fn_auth_by_email(p_email text)
RETURNS TABLE (user_id uuid, organization_id uuid, org_slug text, password_hash text, locked_until timestamptz)
LANGUAGE sql SECURITY DEFINER SET search_path = public AS $$
  SELECT u.id, u.organization_id, o.slug, c.password_hash, c.locked_until
  FROM users u JOIN organizations o ON o.id = u.organization_id LEFT JOIN user_credentials c ON c.user_id = u.id
  WHERE lower(u.email) = lower(p_email) AND u.status = 'active' AND o.status = 'active' $$;

CREATE FUNCTION fn_auth_by_subject(p_subject text)
RETURNS TABLE (user_id uuid, organization_id uuid)
LANGUAGE sql SECURITY DEFINER SET search_path = public AS $$
  SELECT u.id, u.organization_id FROM users u JOIN organizations o ON o.id = u.organization_id
  WHERE u.external_subject = p_subject AND u.status = 'active' AND o.status = 'active' $$;

CREATE FUNCTION fn_auth_api_key(p_hash text)
RETURNS TABLE (id uuid, organization_id uuid, project_id uuid, name text, permissions jsonb)
LANGUAGE sql SECURITY DEFINER SET search_path = public AS $$
  UPDATE api_keys k SET last_used_at = NOW() FROM organizations o
  WHERE k.key_hash = p_hash AND k.revoked_at IS NULL AND (k.expires_at IS NULL OR k.expires_at > NOW())
    AND o.id = k.organization_id AND o.status = 'active'
  RETURNING k.id, k.organization_id, k.project_id, k.name::text, k.permissions $$;

CREATE FUNCTION fn_resolve_channel(p_id uuid, p_key text)
RETURNS TABLE (id uuid, project_id uuid, organization_id uuid)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public AS $$
  SELECT c.id, c.project_id, p.organization_id FROM channels c JOIN projects p ON p.id = c.project_id
  WHERE (p_id IS NOT NULL AND c.id = p_id) OR (p_key IS NOT NULL AND c.public_key = p_key) $$;

CREATE FUNCTION fn_polling_channels()
RETURNS TABLE (id uuid, project_id uuid, organization_id uuid)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public AS $$
  SELECT c.id, c.project_id, p.organization_id FROM channels c JOIN projects p ON p.id = c.project_id
  WHERE c.channel_type = 'telegram' AND c.status = 'active' AND c.config->>'mode' = 'polling' $$;

CREATE FUNCTION fn_create_organization(p_name text, p_slug text, p_settings jsonb)
RETURNS uuid LANGUAGE sql SECURITY DEFINER SET search_path = public AS $$
  INSERT INTO organizations (name, slug, settings) VALUES (p_name, p_slug, p_settings) RETURNING id $$;

CREATE FUNCTION fn_list_organizations()
RETURNS TABLE (id uuid, name text, slug text, status text, created_at timestamptz)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public AS $$
  SELECT id, name::text, slug::text, status::text, created_at FROM organizations ORDER BY created_at $$;

CREATE FUNCTION fn_active_projects()
RETURNS TABLE (id uuid, organization_id uuid)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public AS $$
  SELECT p.id, p.organization_id FROM projects p JOIN organizations o ON o.id = p.organization_id
  WHERE p.status = 'active' AND o.status = 'active' $$;

-- Kuyruktan iş al: hazır ya da lease süresi dolmuş (worker çökmüş) işler
CREATE FUNCTION fn_claim_job(p_kinds text[], p_lease_seconds int)
RETURNS SETOF jobs LANGUAGE sql SECURITY DEFINER SET search_path = public AS $$
  UPDATE jobs SET status = 'running', attempts = attempts + 1, lease_token = gen_random_uuid(),
                  lease_expires_at = NOW() + make_interval(secs => p_lease_seconds)
  WHERE id = (
    SELECT j.id FROM jobs j
    WHERE j.kind = ANY(p_kinds)
      AND ((j.status = 'queued' AND j.run_after <= NOW()) OR (j.status = 'running' AND j.lease_expires_at < NOW()))
      AND (j.concurrency_key IS NULL OR NOT EXISTS (
            SELECT 1 FROM jobs r WHERE r.concurrency_key = j.concurrency_key AND r.id <> j.id
              AND (r.status = 'running' OR (r.status = 'queued' AND r.created_at < j.created_at))))
    ORDER BY j.priority DESC, j.created_at
    FOR UPDATE SKIP LOCKED LIMIT 1)
  RETURNING * $$;

CREATE FUNCTION fn_claim_events(p_limit int)
RETURNS SETOF events LANGUAGE sql SECURITY DEFINER SET search_path = public AS $$
  UPDATE events SET dispatched_at = NOW()
  WHERE id IN (SELECT id FROM events WHERE dispatched_at IS NULL ORDER BY created_at FOR UPDATE SKIP LOCKED LIMIT p_limit)
  RETURNING * $$;

CREATE FUNCTION fn_queue_stats()
RETURNS TABLE (kind text, status text, n bigint, oldest timestamptz)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public AS $$
  SELECT kind::text, status::text, count(*), min(created_at) FROM jobs WHERE status IN ('queued','running','dead') GROUP BY 1,2 $$;

DO $$
DECLARE f text;
BEGIN
  FOR f IN SELECT p.oid::regprocedure::text FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
           WHERE n.nspname = 'public' AND p.prosecdef LOOP
    EXECUTE format('REVOKE ALL ON FUNCTION %s FROM PUBLIC', f);
    EXECUTE format('GRANT EXECUTE ON FUNCTION %s TO ailon_app', f);
  END LOOP;
END $$;
