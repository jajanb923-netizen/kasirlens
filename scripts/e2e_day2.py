"""E2E Hari 2 — jalankan pipeline (Groq live bila tersedia) pada 3 struk contoh.

Pemakaian:  KASIRLENS_DB=/tmp/e2e.db python scripts/e2e_day2.py
Tanpa kredensial Groq, pipeline otomatis memakai parser fallback + kamus
aturan (hasil tetap diverifikasi, sumber tercatat 'fallback').

Keluaran: tabel per struk (item, qty, harga, kategori, subtotal) + total
hitung-ulang kode vs total tertera + pemakaian token Groq.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import db  # noqa: E402
from app.groq_client import resolve_client  # noqa: E402
from app.pipeline import process_job  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
SAMPLES = [
    ("struk_warung_01.txt", "Struk warung format qty x harga"),
    ("struk_warung_02.txt", "Struk format Rp + tanggal Indonesia"),
    ("chat_orderan_03.txt", "Chat orderan pelanggan (WhatsApp)"),
]


def main() -> int:
    db_file = os.environ.get("KASIRLENS_DB", "/tmp/kasirlens_e2e_day2.db")
    if os.path.exists(db_file):
        os.remove(db_file)
    db.init_db(db_file)
    client = resolve_client()
    print(f"Groq: {'TERSEDIA (live)' if client else 'TIDAK TERSEDIA -> fallback aturan'}")
    print(f"DB: {db_file}\n")

    total_tokens = 0
    all_ok = True
    for fname, label in SAMPLES:
        text = (ROOT / "data" / "sample_receipts" / fname).read_text(encoding="utf-8")
        job_id = f"e2e-{Path(fname).stem}"
        with db.connect(db_file) as conn:
            db.create_job(conn, job_id, "text", text)
        summary = process_job(job_id, db_path=db_file, groq_client=client)
        ext = summary["audit_trail"]["extractor"]
        cls = summary["audit_trail"]["classifier"]
        for audit in (ext, cls):
            usage = audit.get("usage") or {}
            total_tokens += usage.get("total_tokens", 0) or 0
        ok = summary["reconciles"] is True
        all_ok = all_ok and ok
        print(f"== {fname} — {label}")
        print(f"   toko: {summary['store_name']} | tgl: {summary['date']} "
              f"| akun: {summary['cash_account']} | status: {summary['status']}")
        print(f"   extract: {summary['extraction_source']} "
              f"(percobaan {ext.get('attempts')}) | "
              f"classify: {summary['classification_source']}")
        for it in summary["items"]:
            print(f"   - {it['name']:22s} qty {it['qty']:>5} @ "
                  f"{it['unit_price']:>10} = {float(it['qty']) * float(it['unit_price']):>10.2f} "
                  f"[{it['category']}] conf {it['confidence']:.2f}")
        print(f"   total hitung-ulang: {summary['computed_total']} | "
              f"total tertera: {summary['stated_total']} | "
              f"COCOK: {'YA' if ok else 'TIDAK'}")
        print()
    print(f"TOTAL TOKEN GROQ: {total_tokens}")
    print(f"HASIL E2E: {'SEMUA COCOK' if all_ok else 'ADA YANG TIDAK COCOK'}")
    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
