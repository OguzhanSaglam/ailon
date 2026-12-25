"""Doküman hattı: Parse → Normalize → Chunk → Embed → Index."""
import csv
import io
import re
import unicodedata
from html.parser import HTMLParser

from ..core import db, storage
from ..core.audit import audit, emit
from ..core.i18n import t as _t
from . import models
from .text import chunk, fold, injection_suspected

SUPPORTED = {".pdf", ".docx", ".xlsx", ".csv", ".txt", ".md", ".html", ".htm"}
MAX_BYTES = 25 * 1024 * 1024


class _Html(HTMLParser):
    def __init__(self):
        super().__init__()
        self.out, self.skip = [], 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "noscript", "template"):
            self.skip += 1
        if tag in ("p", "div", "li", "h1", "h2", "h3", "h4", "tr", "br", "section"):
            self.out.append("\n\n" if tag != "br" else "\n")

    def handle_endtag(self, tag):
        if tag in ("script", "style", "noscript", "template"):
            self.skip = max(0, self.skip - 1)

    def handle_data(self, data):
        if not self.skip:
            self.out.append(data)


def _decode(data: bytes) -> str:
    for enc in ("utf-8-sig", "cp1254"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def parse(filename: str, data: bytes) -> list[tuple[str, dict]]:
    """(metin, metadata) bölümleri."""
    ext = "." + filename.rsplit(".", 1)[-1].lower()
    if ext == ".pdf":
        from pypdf import PdfReader
        return [(p.extract_text() or "", {"page": i}) for i, p in enumerate(PdfReader(io.BytesIO(data)).pages, 1)]
    if ext == ".docx":
        from docx import Document
        d = Document(io.BytesIO(data))
        parts = [p.text for p in d.paragraphs] + [" | ".join(c.text for c in r.cells) for t in d.tables for r in t.rows]
        return [("\n\n".join(parts), {})]
    if ext == ".xlsx":
        from openpyxl import load_workbook
        wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        return [(_table([[("" if c is None else str(c)) for c in r] for r in ws.iter_rows(values_only=True)]), {"sheet": ws.title}) for ws in wb.worksheets]
    if ext == ".csv":
        text = _decode(data)
        try:
            dialect = csv.Sniffer().sniff(text[:4096], ",;\t|")
        except csv.Error:
            dialect = csv.excel
        return [(_table(list(csv.reader(io.StringIO(text), dialect))), {})]
    if ext in (".html", ".htm"):
        h = _Html()
        h.feed(_decode(data))
        return [("".join(h.out), {})]
    return [(_decode(data), {})]


def _table(rs: list[list[str]]) -> str:
    if not rs:
        return ""
    head = rs[0]
    return "\n\n".join("; ".join(f"{h}: {v}" for h, v in zip(head, r, strict=False) if v) for r in rs[1:] if any(r)) or " | ".join(head)


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFC", text).replace("\x00", "").replace("\r\n", "\n").replace("\u00ad", "")
    return re.sub(r"\n{3,}", "\n\n", text).strip()


async def process(job: dict) -> None:
    org, project, doc_id = job["organization_id"], job["project_id"], job["ref_id"]

    async def status(value: str, error: str | None = None):
        async with db.tenant(org, project) as conn:
            await conn.execute("UPDATE documents SET processing_status = $2, error = $3 WHERE id = $1", doc_id, value, error)

    async with db.tenant(org, project) as conn:
        doc = await conn.fetchrow("SELECT d.*, k.settings FROM documents d JOIN knowledge_bases k ON k.id = d.knowledge_base_id WHERE d.id = $1", doc_id)
    if not doc:
        return
    try:
        await status("parsing")
        sections = parse(doc["filename"], await storage.get(doc["object_key"]))
        await status("chunking")
        size = doc["settings"].get("chunk_size", 900)
        parts = [(c, meta) for text, meta in sections for c in chunk(normalize(text), size)]
        if not parts:
            raise ValueError(_t("No text could be extracted from the file (it may be a scanned document)."))
        await status("embedding")
        model, vecs = await models.embed(org, project, doc["settings"], [c for c, _ in parts])
    except Exception as e:
        if isinstance(e, models.ModelError) and e.transient and job["attempts"] < job["max_attempts"]:
            raise
        await status("failed", str(e)[:500] or type(e).__name__)
        return
    flagged = sum(injection_suspected(c) for c, _ in parts)
    async with db.tenant(org, project) as conn:
        await conn.execute("DELETE FROM document_chunks WHERE document_id = $1", doc_id)
        for i, ((text, meta), v) in enumerate(zip(parts, vecs, strict=True)):
            cid = await conn.fetchval("INSERT INTO document_chunks (document_id, knowledge_base_id, project_id, chunk_index, content, search_text, metadata) VALUES ($1,$2,$3,$4,$5,$6,$7) RETURNING id",
                                      doc_id, doc["knowledge_base_id"], project, i, text, fold(text), {**doc["metadata"], **meta})
            await conn.execute("INSERT INTO embeddings (chunk_id, project_id, embedding_model, dimension, embedding) VALUES ($1,$2,$3,$4,$5::text::vector)", cid, project, model, len(v), models.vector(v))
        await conn.execute("UPDATE documents SET processing_status = 'ready', error = NULL, metadata = metadata || $2 WHERE id = $1", doc_id, {"injection_flags": flagged} if flagged else {})
        if flagged:
            await audit(conn, org_id=org, project_id=project, action="knowledge.injection_suspected", resource_type="document", resource_id=doc_id, metadata={"chunks": flagged, "filename": doc["filename"]})
        await emit(conn, org_id=org, project_id=project, type_="knowledge.document.processed", data={"document_id": str(doc_id), "chunks": len(parts)})
