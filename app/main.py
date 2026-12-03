"""KasirLens API — FastAPI + SQLite blackboard ledger (Hari 1 skeleton).

Endpoint Hari 1:
  GET  /health            — status service + DB
  POST /api/intake        — terima teks struk/chat → job_id (pipeline agen: Hari 2–3)
  GET  /api/jobs/{id}     — status pipeline + jejak audit
  GET  /api/ledger        — entri buku kas + total (Decimal, dihitung server)
  GET  /api/review        — antrean review manusia (flag auditor)

Upload gambar struk: stub Hari 1 (endpoint menerima tapi menolak dengan
pesan jelas) — implementasi OCR/gambar di Hari 2.
"""

from __future__ import annotations

import os
import uuid

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import JSONResponse

from . import db
from .models import (IntakeRequest, JobOut, LedgerEntryOut, ReviewItemOut,
                     ReviewResolveOut, ReviewResolveRequest)
from .money import add
from .pipeline import process_job, resolve_review

app = FastAPI(
    title="KasirLens",
    description="Multi-agent bookkeeping copilot untuk warung & UMKM Indonesia.",
    version="0.1.0",
)

db.init_db()


@app.get("/health")
def health():
    try:
        with db.connect() as conn:
            conn.execute("SELECT 1").fetchone()
        db_ok = True
    except Exception:
        db_ok = False
    return {"status": "ok" if db_ok else "degraded", "db": "ok" if db_ok else "error",
            "service": "kasirlens", "version": "0.1.0"}


@app.post("/api/intake", response_model=JobOut, status_code=202)
def intake(req: IntakeRequest):
    """Terima teks struk/chat, jalankan pipeline Hari 3 (extract+classify
    +audit). Status akhir "done" (lolos audit, masuk ledger) atau "review"
    (veto auditor, menunggu keputusan manusia). Jejak audit per agen ada
    di audit_trail.
    """
    job_id = uuid.uuid4().hex[:12]
    with db.connect() as conn:
        db.create_job(conn, job_id, req.source, req.text)
    try:
        summary = process_job(job_id)
    except Exception as exc:  # pipeline tidak boleh menggagalkan intake
        with db.connect() as conn:
            db.set_job_status(conn, job_id, "failed", error=str(exc))
            job = db.get_job(conn, job_id)
        return JobOut(job_id=job_id, status="failed", source=req.source,
                      audit_trail=job["audit_trail"], error=str(exc))
    with db.connect() as conn:
        job = db.get_job(conn, job_id)
    return JobOut(job_id=job_id, status=summary["status"], source=req.source,
                  audit_trail=job["audit_trail"])


@app.post("/api/intake/photo", status_code=501)
async def intake_photo(file: UploadFile = File(...)):
    """Upload gambar struk — STUB Hari 1, implementasi Hari 2."""
    return JSONResponse(
        status_code=501,
        content={"detail": "Upload foto struk belum aktif (Hari 2). "
                           "Sementara pakai POST /api/intake dengan teks struk.",
                 "filename": file.filename},
    )


@app.get("/api/jobs/{job_id}", response_model=JobOut)
def get_job(job_id: str):
    with db.connect() as conn:
        job = db.get_job(conn, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job tidak ditemukan")
    return JobOut(job_id=job["id"], status=job["status"], source=job["source"],
                  audit_trail=job["audit_trail"], error=job["error"])


@app.get("/api/ledger")
def get_ledger(date: str | None = None):
    """Entri buku kas + total pemasukan/pengeluaran (dihitung server, Decimal)."""
    with db.connect() as conn:
        rows = db.list_ledger(conn, date)
    entries = [LedgerEntryOut(**r) for r in rows]
    pemasukan = add(e.amount for e in entries if e.kind == "masuk")
    pengeluaran = add(e.amount for e in entries if e.kind == "keluar")
    return {
        "date": date,
        "entries": [e.model_dump() for e in entries],
        "total_pemasukan": str(pemasukan),
        "total_pengeluaran": str(pengeluaran),
        "saldo": str(pemasukan - pengeluaran),
    }


@app.get("/api/review")
def get_review():
    """Antrean transaksi yang butuh keputusan manusia (veto auditor).

    Tiap flag disertai total hitung-ulang kode vs total tertera dari jejak
    audit job-nya, supaya reviewer bisa memutuskan tanpa membuka job.
    """
    with db.connect() as conn:
        flags = db.list_open_flags(conn)
        out = []
        for f in flags:
            job = db.get_job(conn, f["job_id"])
            rec = (job or {}).get("audit_trail", {}).get("reconcile", {})
            out.append(ReviewItemOut(
                flag_id=f["id"], job_id=f["job_id"], kind=f["kind"],
                detail=f["detail"], status=f["status"],
                computed_total=rec.get("computed_total"),
                stated_total=rec.get("stated_total")).model_dump())
    return {"open": out}


@app.post("/api/review/{flag_id}/resolve", response_model=ReviewResolveOut)
def resolve_review_endpoint(flag_id: int, req: ReviewResolveRequest):
    """Selesaikan satu flag review: setuju (pakai total hitung-ulang kode)
    atau koreksi (item pengganti / total akhir) -> ledger diperbarui +
    keputusan dicatat di jejak audit job."""
    try:
        result = resolve_review(
            flag_id, decision=req.decision,
            corrected_total=req.corrected_total, items=req.items,
            note=req.note)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        msg = str(exc)
        if "sudah" in msg and "tidak bisa" in msg:
            raise HTTPException(status_code=409, detail=msg) from exc
        raise HTTPException(status_code=422, detail=msg) from exc
    return ReviewResolveOut(
        flag_id=result["flag_id"], job_id=result["job_id"],
        decision=result["decision"], status=result["status"],
        ledger_entries=[LedgerEntryOut(**e)
                        for e in result["ledger_entries"]],
        resolution=result["resolution"])


@app.get("/")
def root():
    return {"service": "kasirlens", "version": "0.1.0",
            "docs": "/docs", "health": "/health"}
