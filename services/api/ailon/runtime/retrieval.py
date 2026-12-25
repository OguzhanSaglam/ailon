"""Hibrit RAG araması (vektör + tam metin → RRF → rerank) ve hafıza araması."""
from uuid import UUID

from ..core import db
from . import models
from .text import stems


def _rerank(query: str, items: list[dict], limit: int) -> list[dict]:
    q = set(stems(query))
    for it in items:
        words = set(stems(it["content"] + " " + it.get("source", "")))
        it["score"] = round(0.65 * (len(q & words) / len(q) if q else 0) + 0.35 * max(0.0, it.pop("similarity")), 4)
    items.sort(key=lambda x: -x["score"])
    return items[:limit]


async def search_knowledge(org_id, project_id, kb_ids: list[UUID], query: str, limit: int = 5, metadata: dict | None = None,
                           min_score: float = 0.12) -> list[dict]:
    if not kb_ids or not query.strip():
        return []
    async with db.tenant(org_id, project_id) as conn:
        kbs = await conn.fetch("SELECT id, name, settings FROM knowledge_bases WHERE project_id = $1 AND id = ANY($2::uuid[])", project_id, kb_ids)
    found: dict[UUID, dict] = {}
    ranks: dict[UUID, float] = {}
    for kb in kbs:
        model, vecs = await models.embed(org_id, project_id, kb["settings"], [query])
        terms = " | ".join(f"{s}:*" for s in dict.fromkeys(stems(query)))
        async with db.tenant(org_id, project_id) as conn:
            await conn.execute("SET LOCAL hnsw.iterative_scan = strict_order")
            # project_id filtresi RLS'e ek olarak zorunlu
            by_vector = await conn.fetch(
                """SELECT c.id, c.content, c.chunk_index, c.metadata, d.id AS document_id, d.filename AS source, 1 - (e.embedding <=> $1::text::vector) AS similarity
                   FROM embeddings e JOIN document_chunks c ON c.id = e.chunk_id JOIN documents d ON d.id = c.document_id
                   WHERE e.project_id = $2 AND c.knowledge_base_id = $3 AND e.embedding_model = $4 AND d.processing_status = 'ready' AND c.metadata @> $5
                   ORDER BY e.embedding <=> $1::text::vector LIMIT 20""", models.vector(vecs[0]), project_id, kb["id"], model, metadata or {})
            by_text = await conn.fetch(
                """SELECT c.id, c.content, c.chunk_index, c.metadata, d.id AS document_id, d.filename AS source, 0::float8 AS similarity
                   FROM document_chunks c JOIN documents d ON d.id = c.document_id, to_tsquery('simple', $1) q
                   WHERE c.project_id = $2 AND c.knowledge_base_id = $3 AND d.processing_status = 'ready' AND c.metadata @> $4
                     AND to_tsvector('simple', coalesce(c.search_text, c.content)) @@ q
                   ORDER BY ts_rank(to_tsvector('simple', coalesce(c.search_text, c.content)), q) DESC LIMIT 20""",
                terms, project_id, kb["id"], metadata or {}) if terms else []
        for lst in (by_vector, by_text):
            for i, r in enumerate(lst):
                ranks[r["id"]] = ranks.get(r["id"], 0) + 1 / (60 + i)
                item = found.setdefault(r["id"], {**dict(r), "knowledge_base": kb["name"]})
                item["similarity"] = max(item["similarity"], r["similarity"])
    top = sorted(found.values(), key=lambda x: -ranks[x["id"]])[:20]
    return [x for x in _rerank(query, top, limit) if x["score"] >= min_score]


async def search_memory(org_id, project_id, query: str, *, agent_id: UUID | None = None, external_user_id: str | None = None,
                        types: list[str] | None = None, limit: int = 5, runtime: bool = False) -> list[dict]:
    """runtime=True iken access policy uygulanır: kullanıcıya ait kayıt yalnızca o kullanıcıyla konuşurken okunur."""
    model, vecs = await models.embed(org_id, project_id, {}, [query])
    async with db.tenant(org_id, project_id) as conn:
        await conn.execute("SET LOCAL hnsw.iterative_scan = strict_order")
        rs = await conn.fetch(
            """SELECT m.id, m.memory_type, m.content, m.confidence, m.verification_status, m.agent_id, m.source_reference, m.created_at,
                      1 - (e.embedding <=> $1::text::vector) AS similarity
               FROM embeddings e JOIN memory_records m ON m.id = e.memory_record_id
               WHERE e.project_id = $2 AND m.project_id = $2 AND e.embedding_model = $3 AND (m.expires_at IS NULL OR m.expires_at > NOW())
                 AND m.verification_status <> 'rejected' AND ($4::text[] IS NULL OR m.memory_type = ANY($4))
                 AND (NOT $5 OR (
                        (m.agent_id IS NULL OR m.agent_id = $6 OR m.memory_type = 'shared')
                        AND (NOT m.access_policy ? 'agents' OR m.access_policy->'agents' ? $6::text)
                        AND (m.source_reference->>'external_user_id' IS NULL OR m.source_reference->>'external_user_id' = $7)))
               ORDER BY e.embedding <=> $1::text::vector LIMIT $8""",
            models.vector(vecs[0]), project_id, model, types, runtime, agent_id, external_user_id, limit)
    return [{**dict(r), "similarity": round(r["similarity"], 4)} for r in rs if r["similarity"] > 0.05]


async def write_memory(conn, *, org_id, project_id, memory_type: str, text: str, agent_id=None, conversation_id=None, owner_user_id=None,
                       source: dict | None = None, confidence: float | None = None, expires_at=None, access_policy: dict | None = None,
                       verification: str = "unverified", content: dict | None = None) -> UUID:
    model, vecs = await models.embed(org_id, project_id, {}, [text])
    mid = await conn.fetchval(
        """INSERT INTO memory_records (project_id, organization_id, agent_id, conversation_id, owner_user_id, memory_type, content, source_reference,
                                       confidence, expires_at, access_policy, verification_status)
           VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12) RETURNING id""",
        project_id, org_id, agent_id, conversation_id, owner_user_id, memory_type, {**(content or {}), "text": text}, source, confidence,
        expires_at, access_policy or {}, verification)
    await conn.execute("INSERT INTO embeddings (memory_record_id, project_id, embedding_model, dimension, embedding) VALUES ($1,$2,$3,$4,$5::text::vector)",
                       mid, project_id, model, len(vecs[0]), models.vector(vecs[0]))
    return mid
