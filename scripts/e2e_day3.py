"""E2E Hari 3 — Auditor + blackboard + review queue + ledger Decimal.

Menjalankan pipeline (Groq live bila tersedia) pada 4 struk contoh:
  - 3 struk benar (Hari 2)  -> status done, ledger terisi
  - 1 struk total SALAH     -> status review, flag total_tidak_cocok,
                               ledger KOSONG sampai manusia resolve
Lalu resolve via API (TestClient): setuju -> ledger terisi dari total
hitung-ulang kode; koreksi total -> entri agregat.

Pemakaian:  KASIRLENS_DB=/tmp/e2e3.db python scripts/e2e_day3.py
Tanpa kredensial Groq, Auditor memakai aturan deterministik saja
(verdict tetap benar untuk kasus ini — total salah ditangkap kode).

Keluaran: tabel per struk (verdict, flag, status, ledger) + pemakaian
token Groq + hasil resolve.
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
    ("struk_warung_01.txt", "text", "Struk benar (178.500)"),
    ("struk_warung_02.txt", "text", "Struk benar (60.000)"),
    ("chat_orderan_03.txt", "chat", "Chat benar (148.500)"),
    ("struk_salah_total_04.txt", "text",
     "Struk SALAH TOTAL (item 148.500 vs tertera 99.999)"),
]


def main() -> int:
    db_file = os.environ.get("KASIRLENS_DB", "/tmp/kasirlens_e2e_day3.db")
    if os.path.exists(db_file):
        os.remove(db_file)
    db.init_db(db_file)
    client = resolve_client()
    print(f"Groq: {'TERSEDIA (live)' if client else 'TIDAK TERSEDIA -> fallback aturan'}")
    print(f"DB: {db_file}\n")

    total_tokens = 0
    all_ok = True
    bad_job_id = None
    for fname, source, label in SAMPLES:
        text = (ROOT / "data" / "sample_receipts" / fname).read_text(encoding="utf-8")
        job_id = f"e2e3-{Path(fname).stem}"
        with db.connect(db_file) as conn:
            db.create_job(conn, job_id, source, text)
        summary = process_job(job_id, db_path=db_file, groq_client=client)
        for agent in ("extractor", "classifier", "auditor"):
            usage = (summary["audit_trail"].get(agent) or {}).get("usage") or {}
            total_tokens += usage.get("total_tokens", 0) or 0
        expect_review = "SALAH" in label
        ok = (summary["status"] == "review") if expect_review else (
            summary["status"] == "done")
        all_ok = all_ok and ok
        if expect_review:
            bad_job_id = job_id
        print(f"== {fname} — {label}")
        print(f"   status: {summary['status']} | audit: {summary['audit_verdict']} "
              f"({summary['audit_source']})")
        print(f"   hitung-ulang: {summary['computed_total']} | "
              f"tertera: {summary['stated_total']} | cocok: {summary['reconciles']}")
        for flag in summary["flags"]:
            print(f"   FLAG [{flag['kind']}] ({flag['source']}): {flag['detail']}")
        print(f"   ledger: {len(summary['ledger_entries'])} entri, "
              f"total {summary['ledger_total']}")
        print(f"   HASIL: {'SESUAI HARAPAN' if ok else '!!! TIDAK SESUAI HARAPAN'}")
        print()

    # --- resolve via API: struk salah total disetujui (pakai hitung-ulang) --
    print("== Resolve via API (setuju) untuk struk salah total")
    os.environ["KASIRLENS_DB"] = db_file
    from fastapi.testclient import TestClient  # noqa: E402

    from app.main import app  # noqa: E402

    api = TestClient(app)
    review = api.get("/api/review").json()
    print(f"   antrean review terbuka: {len(review['open'])}")
    assert len(review["open"]) == 1, "harusnya tepat 1 flag terbuka"
    flag = review["open"][0]
    print(f"   flag: [{flag['kind']}] {flag['detail']}")
    print(f"   computed_total={flag['computed_total']} "
          f"stated_total={flag['stated_total']}")
    ledger_before = api.get("/api/ledger").json()
    print(f"   ledger sebelum resolve: {len(ledger_before['entries'])} entri, "
          f"pengeluaran {ledger_before['total_pengeluaran']}, "
          f"pemasukan {ledger_before['total_pemasukan']}")
    r = api.post(f"/api/review/{flag['flag_id']}/resolve",
                 json={"decision": "setuju"})
    assert r.status_code == 200, r.text
    body = r.json()
    print(f"   resolve: {body['decision']} -> job {body['status']}, "
          f"{len(body['ledger_entries'])} entri ledger")
    ledger_after = api.get("/api/ledger").json()
    print(f"   ledger sesudah resolve: {len(ledger_after['entries'])} entri, "
          f"pengeluaran {ledger_after['total_pengeluaran']}, "
          f"pemasukan {ledger_after['total_pemasukan']}, "
          f"saldo {ledger_after['saldo']}")
    review_after = api.get("/api/review").json()
    print(f"   antrean review sesudah resolve: {len(review_after['open'])}")
    # Harapan: 3 struk benar (5+4+3=12 entri) + struk salah (3 entri setuju)
    # = 15 entri; pengeluaran 178500+60000+148500=387000; pemasukan 148500.
    expect_entries = 15
    expect_keluar = "387000.00"
    expect_masuk = "148500.00"
    ok_ledger = (len(ledger_after["entries"]) == expect_entries
                 and ledger_after["total_pengeluaran"] == expect_keluar
                 and ledger_after["total_pemasukan"] == expect_masuk
                 and len(review_after["open"]) == 0)
    all_ok = all_ok and ok_ledger
    print(f"   HASIL LEDGER: {'SESUAI HARAPAN' if ok_ledger else '!!! TIDAK SESUAI'} "
          f"(harap {expect_entries} entri, keluar {expect_keluar}, "
          f"masuk {expect_masuk})")
    print(f"\nTOTAL TOKEN GROQ: {total_tokens}")
    print(f"HASIL E2E: {'SEMUA SESUAI HARAPAN' if all_ok else 'ADA YANG GAGAL'}")
    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
