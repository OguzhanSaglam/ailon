-- RBAC matrisi (AILON-Security/SECURITY-ARCHITECTURE.md §2). organization_id NULL = sistem rolü.
INSERT INTO roles (name, scope, permissions) VALUES
 ('Platform Administrator','system','["read","system:manage","users:manage","traces:read","audit:read","policies:write"]'),
 ('Organization Owner','organization','["read","users:manage","projects:create","agents:write","agents:deploy","tools:write","tools:execute","approvals:decide","conversations:read","conversations:handoff","traces:read","audit:read","policies:write"]'),
 ('Organization Admin','organization','["read","users:manage","projects:create","agents:write","agents:deploy","tools:write","tools:execute","approvals:decide","conversations:read","conversations:handoff","traces:read","audit:read","policies:write"]'),
 ('Project Manager','project','["read","projects:create","agents:write","agents:deploy","tools:write","tools:execute","approvals:decide","conversations:read","conversations:handoff","traces:read","audit:read"]'),
 ('Agent Developer','project','["read","agents:write","tools:write","tools:execute","conversations:read","traces:read"]'),
 ('Agent Operator','project','["read","agents:deploy","tools:execute","approvals:decide","conversations:read","conversations:handoff","traces:read"]'),
 ('Support Agent','project','["read","conversations:read","conversations:handoff"]'),
 ('Auditor','organization','["read","traces:read","audit:read"]'),
 ('Viewer','organization','["read"]');
CREATE UNIQUE INDEX uq_roles_system_name ON roles (name) WHERE organization_id IS NULL;
