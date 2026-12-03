"""Tes pipeline Hari 2 — intake -> extract -> classify, end-to-end.

Jalur LLM dipakai lewat fake client; jalur fallback lewat
KASIRLENS_DISABLE_LLM=1. Keduanya harus menghasilkan item + kategori
tersimpan di DB dan total hitung-ulang cocok dengan total tertera.
"""

import json
from pathlib import Path

import pytest

from app import db
from app.pipeline import process_job

FIXTURES = Path(__file__).parent.parent / "data" / "sample_receipts"

EXPECTED = {
    "struk_warung_01.txt": {"items": 5, "stated": "178500.00",
                            "categories": {"Beras 5kg": "dagangan",
                                           "Minyak Goreng 1L": "dagangan",
                                           "Gula Pasir 1kg": "dagangan",
                                           "Kopi Kapal Api": "dagangan",
                                           "Indomie Goreng": "dagangan"}},
    "struk_warung_02.txt": {"items": 4, "stated": "60000.00",
                            "categories": {"Rokok Surya 16": "dagangan",
                                           "Teh Botol Sosro": "dagangan",
                                           "Kantong Plastik 1 pack": "operasional",
                                           "Gas LPG 3kg": "operasional"}},
    "chat_orderan_03.txt": {"items": 3, "stated": "148500.00",
                            "categories": {"Beras 5kg": "dagangan",
                                           "Minyak": "dagangan",
                                           "Gula": "dagangan"}},
}


class FakeGroq:
    """LLM palsu yang meniru jawaban benar untuk struk contoh."""

    def __init__(self, extractor_json, classifier_json, auditor_json=None):
        self.extractor_json = extractor_json
        self.classifier_json = classifier_json
        self.auditor_json = auditor_json or json.dumps({
            "verdict": "ok", "alasan": "semua item wajar", "flags": []})

    def chat(self, messages, **kwargs):
        system = messages[0]["content"]
        if "Extractor" in system:
            return {"text": self.extractor_json, "usage": {"total_tokens": 100}}
        if "Auditor" in system:
            return {"text": self.auditor_json, "usage": {"total_tokens": 200}}
        return {"text": self.classifier_json, "usage": {"total_tokens": 50}}


@pytest.fixture
def _db(tmp_path, monkeypatch):
    db_file = str(tmp_path / "pipe.db")
    monkeypatch.setenv("KASIRLENS_DB", db_file)
    # Matikan LLM di tes pipeline: jalur fallback deterministik, tanpa jaringan.
    monkeypatch.setenv("KASIRLENS_DISABLE_LLM", "1")
    db.init_db(db_file)
    return db_file


_JOB_SEQ = [0]


def _run_job(db_file, text, source="text", groq_client=None):
    _JOB_SEQ[0] += 1
    job_id = f"jobtest{_JOB_SEQ[0]:03d}"
    with db.connect(db_file) as conn:
        db.create_job(conn, job_id, source, text)
    return process_job(job_id, db_path=db_file, groq_client=groq_client)


def test_pipeline_fallback_ketiga_struk(_db):
    """Tanpa LLM: parser + kamus aturan harus menyelesaikan 3 struk."""
    for name, exp in EXPECTED.items():
        text = (FIXTURES / name).read_text(encoding="utf-8")
        source = "chat" if "chat" in name else "text"
        summary = _run_job(_db, text, source=source)
        assert summary["status"] == "done"
        assert summary["audit_verdict"] == "ok"
        assert summary["flags"] == []
        assert len(summary["items"]) == exp["items"], name
        assert summary["stated_total"] == exp["stated"], name
        assert summary["computed_total"] == exp["stated"], name
        assert summary["reconciles"] is True, name
        assert summary["extraction_source"] == "fallback", name
        for item in summary["items"]:
            assert item["category"] == exp["categories"][item["name"]], name
        with db.connect(_db) as conn:
            rows = db.list_items(conn, summary["job_id"])
            ledger = db.list_ledger_for_job(conn, summary["job_id"])
        assert len(rows) == exp["items"]
        # Lolos audit -> ledger terisi, total ledger = total struk (Decimal).
        assert len(ledger) == exp["items"], name
        from app.money import add

        assert str(add(e["amount"] for e in ledger)) == exp["stated"], name
        # Chat orderan pelanggan = pemasukan, struk belanja = pengeluaran.
        kind = "masuk" if "chat" in name else "keluar"
        assert all(e["kind"] == kind for e in ledger), name


def test_pipeline_llm_fake_ketiga_struk(_db):
    """Dengan LLM (fake): hasil sama, sumber tercatat 'llm'."""
    for name, exp in EXPECTED.items():
        text = (FIXTURES / name).read_text(encoding="utf-8")
        # LLM fake mengembalikan item yang sama dengan parser (harga disalin
        # dari fixture agar total cocok — LLM dilarang menghitung total).
        from app.parser import parse_receipt_text

        receipt, _ = parse_receipt_text(text)
        items_json = [{"name": it.name, "qty": float(it.qty),
                       "unit_price": float(it.unit_price),
                       "confidence": 0.9} for it in receipt.items]
        extractor_json = json.dumps({
            "store_name": receipt.store_name, "date": receipt.date,
            "items": items_json,
            "stated_total": float(receipt.stated_total),
            "cash_account": receipt.cash_account.value, "confidence": 0.9})
        classifier_json = json.dumps({"hasil": [
            {"index": i, "kategori": c}
            for i, c in enumerate(exp["categories"].values())]})
        fake = FakeGroq(extractor_json, classifier_json)
        summary = _run_job(_db, text, groq_client=fake)
        assert summary["status"] == "done"
        assert summary["audit_verdict"] == "ok"
        assert summary["extraction_source"] == "llm", name
        assert summary["classification_source"] == "llm", name
        assert summary["audit_source"] == "llm", name
        assert summary["reconciles"] is True, name
        assert len(summary["items"]) == exp["items"], name


def test_pipeline_total_tidak_cocok_masuk_review(_db):
    """Total salah -> veto auditor -> status review, TIDAK masuk ledger."""
    text = "TOKO A\nBeras 1x 50000\nTOTAL 99999"
    summary = _run_job(_db, text)
    assert summary["status"] == "review"
    assert summary["audit_verdict"] == "veto"
    assert summary["reconciles"] is False
    assert summary["computed_total"] == "50000.00"
    assert summary["stated_total"] == "99999.00"
    kinds = [f["kind"] for f in summary["flags"]]
    assert "total_tidak_cocok" in kinds
    assert summary["ledger_entries"] == []
    with db.connect(_db) as conn:
        assert db.list_ledger_for_job(conn, summary["job_id"]) == []
        flags = db.list_flags_for_job(conn, summary["job_id"])
    assert len(flags) == 1 and flags[0]["status"] == "open"


def test_pipeline_llm_veto_masuk_review(_db):
    """LLM fake mem-veto (harga absurd) -> review walau total cocok."""
    text = "TOKO A\nBeras 1x 50000\nTOTAL 50000"
    from app.parser import parse_receipt_text

    receipt, _ = parse_receipt_text(text)
    items_json = [{"name": it.name, "qty": float(it.qty),
                   "unit_price": float(it.unit_price),
                   "confidence": 0.9} for it in receipt.items]
    extractor_json = json.dumps({
        "store_name": receipt.store_name, "date": receipt.date,
        "items": items_json, "stated_total": 50000.0,
        "cash_account": "tunai", "confidence": 0.9})
    classifier_json = json.dumps(
        {"hasil": [{"index": 0, "kategori": "dagangan"}]})
    auditor_json = json.dumps({
        "verdict": "veto", "alasan": "harga beras tidak masuk akal",
        "flags": [{"kind": "harga_tidak_wajar",
                   "detail": "Beras Rp 50.000/kg terlalu mahal"}]})
    fake = FakeGroq(extractor_json, classifier_json, auditor_json)
    summary = _run_job(_db, text, groq_client=fake)
    assert summary["status"] == "review"
    assert summary["audit_verdict"] == "veto"
    assert summary["audit_source"] == "llm"
    assert summary["ledger_entries"] == []


def test_pipeline_job_tidak_ada(tmp_path):
    db_file = str(tmp_path / "kosong.db")
    db.init_db(db_file)
    with pytest.raises(ValueError):
        process_job("tidakada", db_path=db_file)
