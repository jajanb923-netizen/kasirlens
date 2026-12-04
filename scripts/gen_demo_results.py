"""Generator hasil demo tersimpan — KasirLens Hari 4.

Menjalankan pipeline (Groq live bila tersedia) pada 11 data contoh sintetis
(8 struk + 3 chat) lalu menulis `demo_results.json` di root repo. File ini
dibaca frontend GitHub Pages dalam MODE DEMO — saat backend HF Spaces belum
hidup — supaya juri tetap melihat alur penuh (job + jejak audit + ledger +
antrean review) dari hasil pipeline NYATA yang sudah dijalankan, dengan
label sumber yang jujur.

Pemakaian:  python scripts/gen_demo_results.py
DB kerja: /tmp/kasirlens_demo_day4.db (BUKAN kasirlens.db; tidak ikut push).
Tanpa kredensial Groq, pipeline memakai parser fallback + aturan audit.

Keluaran: demo_results.json + tabel verifikasi (status, total hitung-ulang
vs tertera, entri ledger, flag). Keluar kode 1 bila ada sampel "done" yang
totalnya tidak cocok dengan yang tertera (tanda data contoh / prompt salah).
"""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import db  # noqa: E402
from app.groq_client import resolve_client  # noqa: E402
from app.money import add  # noqa: E402
from app.pipeline import process_job  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
DB_FILE = "/tmp/kasirlens_demo_day4.db"
OUT_FILE = ROOT / "demo_results.json"

# (file, source, label, total tertera yang diharapkan)
SAMPLES = [
    ("struk_warung_01.txt", "text", "Struk 01 — Warung Berkah Jaya (2 Des)", "178500"),
    ("struk_warung_02.txt", "text", "Struk 02 — Toko Sinar Pagi (2 Des)", "60000"),
    ("chat_orderan_03.txt", "chat", "Chat 03 — Orderan Bu Siti (2 Des)", "148500"),
    ("struk_salah_total_04.txt", "text", "Struk 04 — Total SENGAJA salah (3 Des)", "99999"),
    ("struk_warung_05.txt", "text", "Struk 05 — Toko Berkah Jaya (3 Des)", "132000"),
    ("struk_warung_06.txt", "text", "Struk 06 — Warung Sembako Makmur (4 Des)", "233500"),
    ("struk_warung_07.txt", "text", "Struk 07 — Toko Sinar Abadi (4 Des)", "108500"),
    ("struk_warung_08.txt", "text", "Struk 08 — Warung Berkah Jaya (4 Des)", "34500"),
    ("struk_warung_09.txt", "text", "Struk 09 — Toko Sinar Pagi (4 Des)", "133500"),
    ("chat_orderan_10.txt", "chat", "Chat 10 — Orderan Pak Budi (QRIS)", "120000"),
    ("chat_orderan_11.txt", "chat", "Chat 11 — Orderan Bu Ani (transfer)", "306000"),
]


def main() -> int:
    if os.path.exists(DB_FILE):
        os.remove(DB_FILE)
    db.init_db(DB_FILE)
    client = resolve_client()
    print(f"Groq: {'TERSEDIA (live)' if client else 'TIDAK TERSEDIA -> fallback aturan'}")
    print(f"DB: {DB_FILE}\n")

    total_tokens = 0
    jobs_out = []
    all_ok = True
    for fname, source, label, expect_stated in SAMPLES:
        text = (ROOT / "data" / "sample_receipts" / fname).read_text(encoding="utf-8")
        # Buang baris penanda SINTETIS agar tidak masuk pipeline.
        text_clean = "\n".join(
            ln for ln in text.splitlines()
            if not ln.startswith("DATA SINTETIS"))
        job_id = f"demo4-{Path(fname).stem}"
        with db.connect(DB_FILE) as conn:
            db.create_job(conn, job_id, source, text_clean)
        summary = process_job(job_id, db_path=DB_FILE, groq_client=client)
        for agent in ("extractor", "classifier", "auditor"):
            usage = (summary["audit_trail"].get(agent) or {}).get("usage") or {}
            total_tokens += usage.get("total_tokens", 0) or 0
        expect_review = "SENGAJA salah" in label
        ok_status = (summary["status"] == "review") if expect_review else (
            summary["status"] == "done")
        ok_total = (Decimal(summary["computed_total"])
                    == Decimal(expect_stated) if not expect_review else True)
        ok = ok_status and ok_total
        all_ok = all_ok and ok
        print(f"== {fname} — {label}")
        print(f"   status: {summary['status']} | audit: {summary['audit_verdict']} "
              f"({summary['audit_source']}) | extract: {summary['extraction_source']} "
              f"| classify: {summary['classification_source']}")
        print(f"   hitung-ulang: {summary['computed_total']} | tertera: "
              f"{summary['stated_total']} (harap {expect_stated}) | "
              f"cocok: {summary['reconciles']}")
        for flag in summary["flags"]:
            print(f"   FLAG [{flag['kind']}]: {flag['detail']}")
        print(f"   ledger: {len(summary['ledger_entries'])} entri, "
              f"total {summary['ledger_total']}")
        print(f"   HASIL: {'SESUAI HARAPAN' if ok else '!!! TIDAK SESUAI HARAPAN'}")
        print()
        with db.connect(DB_FILE) as conn:
            job = db.get_job(conn, job_id)
            items = db.list_items(conn, job_id)
            entries = db.list_ledger_for_job(conn, job_id)
        jobs_out.append({
            "file": fname,
            "label": label,
            "source": source,
            "text": text_clean.strip(),
            "job_id": job_id,
            "status": summary["status"],
            "store_name": summary["store_name"],
            "date": summary["date"],
            "cash_account": summary["cash_account"],
            "items": [
                {"name": it["name"], "qty": it["qty"],
                 "unit_price": it["unit_price"], "category": it["category"],
                 "confidence": it["confidence"], "subtotal": it["subtotal"]}
                for it in items
            ],
            "computed_total": summary["computed_total"],
            "stated_total": summary["stated_total"],
            "reconciles": summary["reconciles"],
            "extraction_source": summary["extraction_source"],
            "classification_source": summary["classification_source"],
            "audit_verdict": summary["audit_verdict"],
            "audit_source": summary["audit_source"],
            "flags": summary["flags"],
            "ledger_entries": entries,
            "ledger_total": summary["ledger_total"],
            "audit_trail": job["audit_trail"],
        })

    # --- ledger per tanggal + antrean review (dari DB yang sama) ---
    with db.connect(DB_FILE) as conn:
        all_entries = db.list_ledger(conn)
        open_flags = db.list_open_flags(conn)
        review_open = []
        for f in open_flags:
            job = db.get_job(conn, f["job_id"])
            rec = (job or {}).get("audit_trail", {}).get("reconcile", {})
            review_open.append({
                "flag_id": f["id"], "job_id": f["job_id"], "kind": f["kind"],
                "detail": f["detail"], "status": f["status"],
                "computed_total": rec.get("computed_total"),
                "stated_total": rec.get("stated_total"),
            })
    ledger_by_date: dict[str, dict] = {}
    for e in all_entries:
        d = ledger_by_date.setdefault(
            e["date"], {"pemasukan": Decimal("0"), "pengeluaran": Decimal("0"),
                        "entries": []})
        amt = Decimal(e["amount"])
        if e["kind"] == "masuk":
            d["pemasukan"] += amt
        else:
            d["pengeluaran"] += amt
        d["entries"].append(e)
    ledger_by_date = {
        d: {"pemasukan": str(v["pemasukan"]), "pengeluaran": str(v["pengeluaran"]),
            "saldo": str(v["pemasukan"] - v["pengeluaran"]),
            "entries": v["entries"]}
        for d, v in sorted(ledger_by_date.items())
    }
    total_masuk = add(Decimal(e["amount"]) for e in all_entries if e["kind"] == "masuk")
    total_keluar = add(Decimal(e["amount"]) for e in all_entries if e["kind"] == "keluar")

    doc = {
        "generated_at": datetime.now(timezone.utc).astimezone().isoformat(),
        "label": ("SINTETIS — hasil pipeline tersimpan (dijalankan 4 Des 2026, "
                  "Groq live bila tersedia; bila tidak, parser fallback). "
                  "Bukan transaksi nyata."),
        "api_base_url_planned": "https://kunyuk95-kasirlens.hf.space",
        "groq_live": bool(client),
        "groq_total_tokens": total_tokens,
        "jobs": jobs_out,
        "ledger_by_date": ledger_by_date,
        "ledger_totals": {
            "entries": len(all_entries),
            "pemasukan": str(total_masuk),
            "pengeluaran": str(total_keluar),
            "saldo": str(total_masuk - total_keluar),
        },
        "review_open": review_open,
    }
    OUT_FILE.write_text(json.dumps(doc, ensure_ascii=False, indent=2),
                        encoding="utf-8")
    print(f"Ditulis: {OUT_FILE} ({OUT_FILE.stat().st_size} byte)")
    print(f"Ledger total: {len(all_entries)} entri, pemasukan {total_masuk}, "
          f"pengeluaran {total_keluar}, saldo {total_masuk - total_keluar}")
    print(f"Antrean review terbuka: {len(review_open)}")
    print(f"TOTAL TOKEN GROQ: {total_tokens}")
    print(f"HASIL: {'SEMUA SESUAI HARAPAN' if all_ok else 'ADA YANG TIDAK SESUAI'}")
    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
