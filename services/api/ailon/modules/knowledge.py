"""Bilgi tabanı ve hafıza."""
import hashlib
import re
from datetime import datetime
from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, File, UploadFile
from pydantic import Field

from ..core import db, storage
from ..core.audit import enqueue
from ..core.auth import Auth, Principal, owned, project_of, scope_sql
from ..core.errors import AppError, invalid, not_found
from ..core.i18n import t as _t
from ..runtime import retrieval
from ..runtime.documents import MAX_BYTES, SUPPORTED
from ..runtime.tools import nudge
from .common import Body, Page, PageSize

router = APIRouter()
K, M = ["Knowledge"], ["Memory"]


class KbCreate(Body):
    project_id: UUID
    name: str = Field(min_length=1, max_length=255)
    description: str | None = None
    embedding_provider_id: UUID | None = None
    embedding_model: str | None = None
    chunk_size: int = Field(default=900, ge=200, le=4000)


class SearchBody(Body):
    query: str = Field(min_length=1, max_length=2000)
    limit: int = Field(default=5, ge=1, le=20)
    metadata: dict = {}


class TextDoc(Body):
    filename: str = Field(pattern=r"^[^/\\]{1,200}\.(txt|md|html|csv)$")
    text: str = Field(min_length=1, max_length=2_000_000)
    metadata: dict = {}


@router.get("/knowledge-bases", tags=K)
async def kbs(p: Principal = Auth, project_id: UUID | None = None):
    args: list = []
    where = scope_sql(p, args, project_id, col="k.project_id")
    async with p.tx() as conn:
        rs = await conn.fetch(f"""SELECT k.*, (SELECT count(*) FROM documents d WHERE d.knowledge_base_id = k.id) AS documents, (SELECT count(*) FROM document_chunks c WHERE c.knowledge_base_id = k.id) AS chunks,
                                  (SELECT count(*) FROM agent_knowledge_bases a WHERE a.knowledge_base_id = k.id) AS agents FROM knowledge_bases k WHERE {where} ORDER BY k.created_at""", *args)
    return {"items": db.rows(rs), "total": len(rs)}


@router.post("/knowledge-bases", status_code=201, tags=K)
async def create_kb(body: KbCreate, p: Principal = Auth):
    if bool(body.embedding_provider_id) != bool(body.embedding_model):
        raise invalid(_t("Provide the embedding provider and model together."))
    s: dict = {"chunk_size": body.chunk_size}
    if body.embedding_provider_id:
        s.update(embedding_provider_id=str(body.embedding_provider_id), embedding_model=body.embedding_model)
    async with p.tx(body.project_id) as conn:
        await project_of(conn, p, body.project_id, "agents:write")
        r = await conn.fetchrow("INSERT INTO knowledge_bases (project_id, name, description, settings) VALUES ($1,$2,$3,$4) RETURNING *", body.project_id, body.name, body.description, s)
        await p.audit(conn, "knowledge_base.created", "knowledge_base", r["id"], body.project_id, name=body.name)
    return dict(r)


@router.delete("/knowledge-bases/{kb_id}", status_code=204, tags=K)
async def delete_kb(kb_id: UUID, p: Principal = Auth):
    async with p.tx() as conn:
        k = await owned(conn, p, "knowledge_bases", kb_id, "agents:write", "Knowledge base")
        keys = [r["object_key"] for r in await conn.fetch("SELECT object_key FROM documents WHERE knowledge_base_id = $1", kb_id)]
        await conn.execute("DELETE FROM knowledge_bases WHERE id = $1", kb_id)
        await p.audit(conn, "knowledge_base.deleted", "knowledge_base", kb_id, k["project_id"], name=k["name"])
    for key in keys:
        await storage.delete(key)


async def _store(p: Principal, kb_id: UUID, filename: str, data: bytes, mime: str | None, metadata: dict) -> dict:
    if "." + filename.rsplit(".", 1)[-1].lower() not in SUPPORTED:
        raise invalid(_t("Supported types: ") + ", ".join(sorted(SUPPORTED)))
    if not data or len(data) > MAX_BYTES:
        raise invalid(_t("The file is empty or larger than 25 MB."))
    digest = hashlib.sha256(data).hexdigest()
    async with p.tx() as conn:
        k = await owned(conn, p, "knowledge_bases", kb_id, "agents:write", "Knowledge base")
        if same := await conn.fetchrow("SELECT id, filename, processing_status FROM documents WHERE knowledge_base_id = $1 AND checksum = $2 AND processing_status <> 'failed'", kb_id, digest):
            return {"document_id": same["id"], "status": same["processing_status"], "duplicate": True}
    doc_id = uuid4()
    key = f"{p.org_id}/{k['project_id']}/documents/{doc_id}/{re.sub(r'[^A-Za-z0-9_.-]', '_', filename)[-120:]}"
    await storage.put(key, data)
    async with p.tx() as conn:
        await conn.execute("INSERT INTO documents (id, knowledge_base_id, filename, object_key, mime_type, checksum, size_bytes, metadata) VALUES ($1,$2,$3,$4,$5,$6,$7,$8)", doc_id, kb_id, filename[:500], key, mime, digest, len(data), metadata)
        await enqueue(conn, org_id=p.org_id, project_id=k["project_id"], kind="document", ref_id=doc_id)
        await p.audit(conn, "document.uploaded", "document", doc_id, k["project_id"], filename=filename, size=len(data))
    await nudge("document")
    return {"document_id": doc_id, "status": "pending", "duplicate": False}


@router.post("/knowledge-bases/{kb_id}/documents", status_code=202, tags=K, summary="Upload a document (processed by a worker)")
async def upload(kb_id: UUID, file: UploadFile = File(), p: Principal = Auth):
    return await _store(p, kb_id, (file.filename or "dosya").replace("\\", "/").rsplit("/", 1)[-1], await file.read(MAX_BYTES + 1), file.content_type, {})


@router.post("/knowledge-bases/{kb_id}/documents/text", status_code=202, tags=K)
async def upload_text(kb_id: UUID, body: TextDoc, p: Principal = Auth):
    return await _store(p, kb_id, body.filename, body.text.encode(), "text/plain", body.metadata)


@router.get("/knowledge-bases/{kb_id}/documents", tags=K)
async def documents(kb_id: UUID, p: Principal = Auth, page: Page = 1, page_size: PageSize = 50):
    async with p.tx() as conn:
        await owned(conn, p, "knowledge_bases", kb_id, "read", "Knowledge base")
        return await db.page(conn, "SELECT d.id, d.filename, d.mime_type, d.size_bytes, d.processing_status, d.error, d.metadata, d.created_at, (SELECT count(*) FROM document_chunks c WHERE c.document_id = d.id) AS chunks FROM documents d WHERE knowledge_base_id = $1", [kb_id], page, page_size, "created_at DESC")


@router.delete("/knowledge-bases/{kb_id}/documents/{document_id}", status_code=204, tags=K)
async def delete_document(kb_id: UUID, document_id: UUID, p: Principal = Auth):
    async with p.tx() as conn:
        k = await owned(conn, p, "knowledge_bases", kb_id, "agents:write", "Knowledge base")
        key = await conn.fetchval("DELETE FROM documents WHERE id = $1 AND knowledge_base_id = $2 RETURNING object_key", document_id, kb_id)
        if not key:
            raise not_found("Document")
        await p.audit(conn, "document.deleted", "document", document_id, k["project_id"])
    await storage.delete(key)


@router.post("/knowledge-bases/{kb_id}/search", tags=K, summary="Try retrieval")
async def search(kb_id: UUID, body: SearchBody, p: Principal = Auth):
    async with p.tx() as conn:
        k = await owned(conn, p, "knowledge_bases", kb_id, "read", "Knowledge base")
    return {"items": await retrieval.search_knowledge(p.org_id, k["project_id"], [kb_id], body.query, body.limit, body.metadata, 0.0)}


# --- Hafıza -----------------------------------------------------------------
MemType = Literal["working", "episodic", "semantic", "procedural", "temporal", "entity", "shared"]


class MemoryCreate(Body):
    project_id: UUID
    memory_type: MemType
    text: str = Field(min_length=1, max_length=8000)
    content: dict = {}
    agent_id: UUID | None = None
    confidence: float | None = Field(default=None, ge=0, le=1)
    expires_at: datetime | None = None
    access_policy: dict = {}
    source_reference: dict | None = None


class MemorySearch(Body):
    project_id: UUID
    query: str = Field(min_length=1, max_length=2000)
    types: list[MemType] | None = None
    limit: int = Field(default=8, ge=1, le=50)


class MemoryPatch(Body):
    verification_status: Literal["unverified", "verified", "rejected"]


@router.get("/memory", tags=M)
async def memory(project_id: UUID, p: Principal = Auth, memory_type: MemType | None = None, page: Page = 1, page_size: PageSize = 30):
    async with p.tx(project_id) as conn:
        await project_of(conn, p, project_id, "conversations:read")
        args: list = [project_id]
        where = "m.project_id = $1"
        if memory_type:
            args.append(memory_type)
            where += " AND m.memory_type = $2"
        return await db.page(conn, f"SELECT m.*, a.name AS agent FROM memory_records m LEFT JOIN agents a ON a.id = m.agent_id WHERE {where}", args, page, page_size, "created_at DESC")


@router.post("/memory", status_code=201, tags=M)
async def add_memory(body: MemoryCreate, p: Principal = Auth):
    async with p.tx(body.project_id) as conn:
        await project_of(conn, p, body.project_id, "agents:write")
        if body.agent_id and not await conn.fetchval("SELECT 1 FROM agents WHERE id = $1 AND project_id = $2", body.agent_id, body.project_id):
            raise AppError("AGENT_NOT_FOUND", _t("Agent not found."), 404)
        mid = await retrieval.write_memory(conn, org_id=p.org_id, project_id=body.project_id, memory_type=body.memory_type, text=body.text, agent_id=body.agent_id, owner_user_id=p.user_id,
                                           source=body.source_reference, confidence=body.confidence, expires_at=body.expires_at, access_policy=body.access_policy, verification="verified", content=body.content)
        await p.audit(conn, "memory.created", "memory", mid, body.project_id, type=body.memory_type)
    return {"id": mid}


@router.post("/memory/search", tags=M)
async def memory_search(body: MemorySearch, p: Principal = Auth):
    async with p.tx(body.project_id) as conn:
        await project_of(conn, p, body.project_id, "conversations:read")
    return {"items": await retrieval.search_memory(p.org_id, body.project_id, body.query, types=body.types, limit=body.limit)}


@router.patch("/memory/{memory_id}", tags=M)
async def verify_memory(memory_id: UUID, body: MemoryPatch, p: Principal = Auth):
    async with p.tx() as conn:
        m = await owned(conn, p, "memory_records", memory_id, "agents:write", "Memory record")
        await conn.execute("UPDATE memory_records SET verification_status = $2 WHERE id = $1", memory_id, body.verification_status)
        await p.audit(conn, f"memory.{body.verification_status}", "memory", memory_id, m["project_id"])
    return {"id": memory_id, **body.model_dump()}


@router.delete("/memory/{memory_id}", status_code=204, tags=M)
async def delete_memory(memory_id: UUID, p: Principal = Auth):
    async with p.tx() as conn:
        m = await owned(conn, p, "memory_records", memory_id, "agents:write", "Memory record")
        await conn.execute("DELETE FROM memory_records WHERE id = $1", memory_id)
        await p.audit(conn, "memory.deleted", "memory", memory_id, m["project_id"])
