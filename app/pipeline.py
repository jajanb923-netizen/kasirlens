"""Pipeline Hari 3 — intake -> extract -> classify -> audit -> done/review.

Orkestrasi empat langkah di atas blackboard SQLite:
  1. Extractor (LLM gpt-oss-20b, fallback parser aturan)
  2. Classifier (LLM batch, fallback kamus kata kunci)
  3. Auditor (aturan deterministik Decimal + LLM gpt-oss-120b)
  4. Ledger / Review — aturan konflik: veto auditor -> job masuk antrean
     review manusia (status "review", flag tersimpan), TIDAK masuk ledger.
     Lolos audit -> entri ledger ditulis dari subtotal kode (Decimal),
     status "done".

Total DIHITUNG kode (Decimal, app.money.reconcile_total) — bukan LLM.
Jenis ledger: source "chat" (orderan pelanggan) = pemasukan ("masuk"),
source lain (struk belanja toko) = pengeluaran ("keluar"). Tanggal entri
= tanggal struk, atau tanggal hari ini bila struk tanpa tanggal.
"""

from __future__ import annotations

from datetime import date as _date
from decimal import Decimal

from . import db
from .agents.auditor import Auditor
from .agents.classifier import Classifier, detect_cash_account
from .agents.extractor import Extractor
from .groq_client import GroqClient
from .models import Item, Receipt
from .money import add, line_total, reconcile_total, to_decimal


def ledger_kind(source: str) -> str:
    """Jenis entri ledger dari sumber intake."""
    return "masuk" if source == "chat" else "keluar"


def post_ledger_entries(conn, job_id: str, items: list[Item], *,
                        entry_date: str, kind: str, account: str,
                        store_name: str | None = None) -> list[dict]:
    """Tulis entri ledger per item. Nominal dari subtotal kode (Decimal).

    Mengembalikan daftar entri yang ditulis (dict baris DB).
    """
    ids = []
    for item in items:
        entry_id = db.insert_ledger_entry(
            conn, job_id, entry_date, kind, item.category.value, account,
            item.name, line_total(item.qty, item.unit_price))
        ids.append(entry_id)
    rows = db.list_ledger_for_job(conn, job_id)
    return [r for r in rows if r["id"] in ids]


def _entry_date(receipt: Receipt) -> str:
    return receipt.date or _date.today().isoformat()


def process_job(job_id: str, *, db_path: str | None = None,
                groq_client: GroqClient | None = None) -> dict:
    """Jalankan pipeline Hari 3 untuk satu job. Kembalikan ringkasan."""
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
        cash_account = detect_cash_account(text)
        db.append_audit(conn, job_id, "reconcile", {
            "computed_total": str(computed),
            "stated_total": str(stated) if stated is not None else None,
            "match": reconciles,
            "cash_account": cash_account.value,
            "store_name": receipt.store_name,
            "date": receipt.date,
        })

        db.set_job_status(conn, job_id, "auditing")
        auditor = Auditor(client=groq_client)
        audit_ctx: dict = {
            "groq_client": groq_client,
            "computed_total": str(computed),
            "stated_total": str(stated) if stated is not None else None,
            "reconciles": reconciles,
        }
        audit = auditor.run(receipt, audit_ctx)
        db.append_audit(conn, job_id, "auditor", audit)

        kind = ledger_kind(job["source"])
        entry_date = _entry_date(receipt)
        ledger_entries: list[dict] = []
        flags: list[dict] = []
        if audit["verdict"] == "veto":
            # Veto -> antrean review manusia, TIDAK masuk ledger.
            for flag in audit["flags"]:
                flag_id = db.insert_flag(
                    conn, job_id, flag["kind"], flag["detail"])
                flags.append({"flag_id": flag_id, **flag})
            db.set_job_status(conn, job_id, "review")
            status = "review"
        else:
            ledger_entries = post_ledger_entries(
                conn, job_id, items, entry_date=entry_date, kind=kind,
                account=cash_account.value, store_name=receipt.store_name)
            db.set_job_status(conn, job_id, "done")
            status = "done"

    return {
        "job_id": job_id,
        "status": status,
        "store_name": receipt.store_name,
        "date": receipt.date,
        "cash_account": cash_account.value,
        "items": [it.model_dump(mode="json") for it in items],
        "computed_total": str(computed),
        "stated_total": str(stated) if stated is not None else None,
        "reconciles": reconciles,
        "extraction_source": ext_audit.get("source"),
        "classification_source": cls_audit.get("source"),
        "audit_verdict": audit["verdict"],
        "audit_source": audit.get("source"),
        "flags": flags,
        "ledger_entries": ledger_entries,
        "ledger_total": str(add(e["amount"] for e in ledger_entries)),
        "audit_trail": {"extractor": ext_audit, "classifier": cls_audit,
                        "auditor": audit},
    }


def resolve_review(flag_id: int, *, db_path: str | None = None,
                   decision: str, corrected_total: Decimal | None = None,
                   items: list[Item] | None = None,
                   note: str | None = None) -> dict:
    """Selesaikan satu flag review (keputusan manusia) -> tulis ledger.

    - "setuju"  : auditor benar; ledger ditulis dari item yang tersimpan
                  (total hitung-ulang kode).
    - "koreksi" : sertakan items pengganti (ganti item + hitung ulang) atau
                  corrected_total (satu entri agregat sebesar nilai itu).
    Flag ditutup (resolved), job jadi "done", keputusan dicatat di jejak
    audit ("review"). Mengembalikan ringkasan resolusi.
    """
    if decision not in ("setuju", "koreksi"):
        raise ValueError(f"decision harus 'setuju' atau 'koreksi': {decision!r}")
    if decision == "koreksi" and items is None and corrected_total is None:
        raise ValueError(
            "koreksi wajib menyertakan 'items' pengganti atau 'corrected_total'")

    with db.connect(db_path) as conn:
        flag = db.get_flag(conn, flag_id)
        if flag is None:
            raise LookupError(f"Flag tidak ditemukan: {flag_id}")
        if flag["status"] != "open":
            raise ValueError(
                f"Flag {flag_id} sudah {flag['status']}, tidak bisa di-resolve lagi")
        job_id = flag["job_id"]
        job = db.get_job(conn, job_id)
        if job is None:
            raise ValueError(f"Job tidak ditemukan: {job_id}")
        stored_items = db.list_items(conn, job_id)
        kind = ledger_kind(job["source"])
        text = job["input_text"]
        account = detect_cash_account(text).value

        if decision == "setuju":
            entry_items = [
                Item(name=r["name"], qty=to_decimal(r["qty"]),
                     unit_price=to_decimal(r["unit_price"]),
                     category=r["category"],
                     confidence=float(r["confidence"]))
                for r in stored_items
            ]
            entry_date = _date.today().isoformat()
            trail = job["audit_trail"].get("reconcile", {})
            entry_date = trail.get("date") or entry_date
            ledger_entries = post_ledger_entries(
                conn, job_id, entry_items, entry_date=entry_date,
                kind=kind, account=account)
            resolution = (
                f"setuju: veto auditor diterima, ledger ditulis dari total "
                f"hitung-ulang kode Rp {add(e['amount'] for e in ledger_entries):,.0f}"
                .replace(",", ".")
            )
        else:  # koreksi
            if items is not None:
                db.replace_items(conn, job_id, items)
                entry_date = _date.today().isoformat()
                ledger_entries = post_ledger_entries(
                    conn, job_id, items, entry_date=entry_date,
                    kind=kind, account=account)
                resolution = (
                    "koreksi: item diganti manusia, ledger ditulis dari item "
                    f"baru (total Rp {add(e['amount'] for e in ledger_entries):,.0f})"
                    .replace(",", ".")
                )
            else:
                assert corrected_total is not None
                # Kategori dominan dari item tersimpan (atau 'lainnya').
                counts: dict[str, int] = {}
                for r in stored_items:
                    counts[r["category"]] = counts.get(r["category"], 0) + 1
                category = (max(counts, key=counts.get)
                            if counts else "lainnya")
                store = job["audit_trail"].get("reconcile", {}).get("store_name")
                entry_date = _date.today().isoformat()
                entry_id = db.insert_ledger_entry(
                    conn, job_id, entry_date, kind, category, account,
                    f"Koreksi manual — {store or job_id} "
                    f"(total dikoreksi manusia)",
                    to_decimal(corrected_total))
                ledger_entries = [r for r in db.list_ledger_for_job(conn, job_id)
                                  if r["id"] == entry_id]
                resolution = (
                    "koreksi: total akhir dikoreksi manusia menjadi "
                    f"{to_decimal(corrected_total)} (satu entri agregat)"
                )

        if note:
            resolution += f" | catatan: {note}"
        db.resolve_flag(conn, flag_id, resolution)
        db.set_job_status(conn, job_id, "done")
        db.append_audit(conn, job_id, "review", {
            "flag_id": flag_id,
            "flag_kind": flag["kind"],
            "flag_detail": flag["detail"],
            "decision": decision,
            "corrected_total": (str(to_decimal(corrected_total))
                                if corrected_total is not None else None),
            "ledger_entry_ids": [e["id"] for e in ledger_entries],
            "resolution": resolution,
        })

    return {
        "flag_id": flag_id,
        "job_id": job_id,
        "decision": decision,
        "status": "done",
        "ledger_entries": ledger_entries,
        "resolution": resolution,
    }
