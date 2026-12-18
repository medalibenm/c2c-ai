"""HTTP API + demo page.  Run: uvicorn ouvrage.api:app --host 0.0.0.0 --port 8000"""
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import __version__, config, embeddings, llm, pipeline, rag
from .rulepack import load_rulepack

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
@asynccontextmanager
async def lifespan(_app):
    rag.ensure_shared_indexes(load_rulepack())
    yield


app = FastAPI(title="Ouvrage – audit de cahiers des charges", version=__version__, lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])
WEB = config.ROOT / "web"
MAX_UPLOAD = 25 * 1024 * 1024


@app.get("/")
def index():
    return FileResponse(WEB / "index.html")


app.mount("/static", StaticFiles(directory=WEB), name="static")


@app.get("/api/health")
def health():
    rp = load_rulepack()
    return {"ok": True, "version": __version__, "llm": llm.describe(), "embeddings": embeddings.model_id(),
            "rules": len(rp.rules), "fields": len(rp.fields), "legal_texts": len(rp.legal)}


async def _read(file: UploadFile):
    data = await file.read()
    if len(data) > MAX_UPLOAD:
        raise HTTPException(413, "Fichier trop volumineux (25 Mo max).")
    return data


@app.post("/api/documents")
async def upload_document(file: UploadFile = File(...)):
    """Steps 1-3: ingest, split into sections, map to the standard structure, propose facts."""
    data = await _read(file)
    try:
        return pipeline.analyze(file.filename or "document.pdf", data)
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.post("/api/demo")
def demo_document():
    """Analyse the bundled demo CDC (deliberately faulty, fictitious)."""
    p = config.ROOT / "demo" / "cdc_demo_faulty.txt"
    return pipeline.analyze(p.name, p.read_bytes())


@app.get("/api/documents/{doc_id}")
def get_document(doc_id: str):
    try:
        return pipeline.summary(pipeline.load_doc(doc_id))
    except (FileNotFoundError, ValueError):
        raise HTTPException(404, "document inconnu")


class AuditRequest(BaseModel):
    facts: dict
    tenant: str | None = None


@app.post("/api/documents/{doc_id}/audit")
def run_audit(doc_id: str, req: AuditRequest):
    """Steps 4-9 with the facts confirmed by the user."""
    try:
        return pipeline.audit(doc_id, req.facts, tenant=req.tenant or None)
    except FileNotFoundError:
        raise HTTPException(404, "document inconnu")
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.get("/api/rules")
def list_rules():
    rp = load_rulepack()
    return [{k: r.get(k) for k in ("id", "family", "title", "when", "severity", "severity_if_not_23_12", "basis", "evidence", "legal_refs", "fix")}
            for r in rp.rules]


@app.get("/api/legal/{legal_id}")
def legal_text(legal_id: str):
    rp = load_rulepack()
    if legal_id not in rp.legal:
        raise HTTPException(404, "texte inconnu")
    return rp.legal[legal_id]


@app.get("/api/structure")
def structure():
    return load_rulepack().structure


# ------------------------------- company documents (per tenant)
@app.post("/api/tenants/{tenant}/documents")
async def upload_company_doc(tenant: str, file: UploadFile = File(...), doc_type: str = Form("policy"), title: str = Form(None),
                             version: str = Form("1"), doc_date: str = Form(None), status: str = Form("current")):
    data = await _read(file)
    try:
        return rag.ingest_company_doc(tenant, file.filename or "doc.pdf", data, doc_type=doc_type, title=title, version=version,
                                      doc_date=doc_date, status=status)
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.get("/api/tenants/{tenant}/documents")
def company_docs(tenant: str):
    try:
        return rag.list_company_docs(tenant)
    except ValueError as e:
        raise HTTPException(400, str(e))


class Supersede(BaseModel):
    doc_id: str | None = None
    title: str | None = None


@app.post("/api/tenants/{tenant}/supersede")
def supersede(tenant: str, req: Supersede):
    if not (req.doc_id or req.title):
        raise HTTPException(400, "doc_id ou title requis")
    return {"updated_chunks": rag.supersede(tenant, title=req.title, doc_id=req.doc_id)}


@app.get("/api/tenants/{tenant}/search")
def company_search(tenant: str, q: str, k: int = 5):
    try:
        return rag.search_company(tenant, q, k=min(k, 20))
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.get("/api/reference/search")
def reference_search(q: str, topic: str | None = None, k: int = 3):
    return rag.search_reference(q, topics=[topic] if topic else None, k=min(k, 10))


class Ask(BaseModel):
    question: str
    scope: str = "legal"   # legal | reference | tenant
    tenant: str | None = None


@app.post("/api/ask")
def ask(req: Ask):
    try:
        return rag.ask(req.question, scope=req.scope, tenant=req.tenant)
    except ValueError as e:
        raise HTTPException(400, str(e))
