"""Pipeline Hari 2 — intake -> extract -> classify -> simpan item.

Orkestrasi dua agen pertama di atas blackboard SQLite:
  1. Extractor (LLM gpt-oss-20b, fallback parser aturan)
  2. Classifier (LLM batch, fallback kamus kata kunci)
  3. Item tersimpan ke tabel items (kategori + confidence per baris)
  4. Jejak audit per agen ditulis ke jobs.audit_trail (sumber llm/fallback,
     percobaan retry, token Groq, total hitung-ulang vs total tertera)

Total DIHITUNG kode (Decimal, app.money.reconcile_total) — bukan LLM.
Status akhir Hari 2: "classifying" (ekstrak+klasifikasi selesai, menunggu
Auditor Hari 3). Job TIDAK PERNAH gagal total karena LLM: fallback aturan
selalu menghasilkan Receipt.
"""

from __future__ import annotations

from . import db
from .agents.classifier import Classifier, detect_cash_account
from .agents.extractor import Extractor
from .groq_client import GroqClient
from .models import Item, Receipt
from .money import add, reconcile_total


def process_job(job_id: str, *, db_path: str | None = None,
                groq_client: GroqClient | None = None) -> dict:
    """Jalankan pipeline Hari 2 untuk satu job. Kembalikan ringkasan."""
    with db.connect(db_path) as conn:
        job = db.get_job(conn, job_id)
        if job is None:
            raise ValueError(f"Job tidak ditemukan: {job_id}")
        text = job["input_text"]

        db.set_job_status(conn, job_id, "extracting")
        extractor = Extractor(client=groq_client)
        ctx: dict = {"groq_client": groq_client}
        receipt = extractor.run(job, ctx)
        ext_audit = ctx.get("extractor", {})
        db.append_audit(conn, job_id, "extractor", ext_audit)

        db.set_job_status(conn, job_id, "classifying")
        classifier = Classifier(client=groq_client)
        categories, cls_audit = classifier.classify_batch(
            receipt.items, context=text, client=groq_client)
        db.append_audit(conn, job_id, "classifier", cls_audit)

        items: list[Item] = []
        for i, item in enumerate(receipt.items):
            item.category = categories.get(i, item.category)
            items.append(item)
        db.insert_items(conn, job_id, items)

        computed = add(it.subtotal for it in items)
        stated = receipt.stated_total
        reconciles = (
            reconcile_total([it.subtotal for it in items], stated)
            if stated is not None else None
        )
        db.append_audit(conn, job_id, "reconcile", {
            "computed_total": str(computed),
            "stated_total": str(stated) if stated is not None else None,
            "match": reconciles,
            "cash_account": detect_cash_account(text).value,
            "store_name": receipt.store_name,
            "date": receipt.date,
        })
        db.set_job_status(conn, job_id, "classifying")

    return {
        "job_id": job_id,
        "status": "classifying",
        "store_name": receipt.store_name,
        "date": receipt.date,
        "cash_account": detect_cash_account(text).value,
        "items": [it.model_dump(mode="json") for it in items],
        "computed_total": str(computed),
        "stated_total": str(stated) if stated is not None else None,
        "reconciles": reconciles,
        "extraction_source": ext_audit.get("source"),
        "classification_source": cls_audit.get("source"),
        "audit_trail": {"extractor": ext_audit, "classifier": cls_audit},
    }
