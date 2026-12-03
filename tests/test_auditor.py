"""Tes Auditor Hari 3 — aturan deterministik + penilaian LLM gpt-oss-120b.

Aturan (rule_audit) selalu jalan tanpa jaringan; LLM hanya menambah
penilaian kewajaran. Total TIDAK PERNAH dihitung LLM — pembandingnya
selalu hitung-ulang kode (Decimal).
"""

import json
from decimal import Decimal

import pytest

from app.agents.auditor import Auditor, rule_audit
from app.groq_client import GroqError
from app.models import Category, Item, Receipt
from app.money import add


def _receipt(items, stated_total=None, confidence=0.9):
    return Receipt(store_name="WARUNG UJI", date="2026-12-03",
                   items=items, stated_total=stated_total,
                   confidence=confidence)


def _item(name, qty, price, category="dagangan"):
    return Item(name=name, qty=Decimal(str(qty)),
                unit_price=Decimal(str(price)),
                category=Category(category), confidence=0.9)


def _totals(receipt):
    computed = add(it.subtotal for it in receipt.items)
    stated = receipt.stated_total
    reconciles = (None if stated is None else
                  abs(computed - stated) <= Decimal("0.01"))
    return computed, stated, reconciles


# --- aturan deterministik -------------------------------------------------

def test_rule_total_cocok_tanpa_flag():
    r = _receipt([_item("Beras 5kg", 1, 55000), _item("Minyak 1L", 2, 38000)],
                 stated_total=Decimal("131000"))
    assert rule_audit(r, *_totals(r)) == []


def test_rule_total_salah_veto():
    r = _receipt([_item("Beras 5kg", 1, 55000)],
                 stated_total=Decimal("99999"))
    flags = rule_audit(r, *_totals(r))
    assert len(flags) == 1
    assert flags[0]["kind"] == "total_tidak_cocok"
    assert "99999" not in flags[0]["detail"]  # detail pakai format Rp
    assert "Rp 99.999" in flags[0]["detail"]
    assert "Rp 55.000" in flags[0]["detail"]
    assert flags[0]["source"] == "rule"


def test_rule_total_tidak_tertera_tidak_veto():
    r = _receipt([_item("Beras 5kg", 1, 55000)], stated_total=None)
    assert rule_audit(r, *_totals(r)) == []


def test_rule_item_duplikat():
    r = _receipt([_item("Beras 5kg", 1, 55000), _item("beras 5KG", 1, 55000)],
                 stated_total=Decimal("110000"))
    kinds = [f["kind"] for f in rule_audit(r, *_totals(r))]
    assert "item_duplikat" in kinds


def test_rule_qty_tidak_wajar():
    r = _receipt([_item("Indomie Goreng", 150, 3500)],
                 stated_total=Decimal("525000"))
    kinds = [f["kind"] for f in rule_audit(r, *_totals(r))]
    assert "qty_tidak_wajar" in kinds
    # Batas: qty 100 masih lolos.
    r2 = _receipt([_item("Indomie Goreng", 100, 3500)],
                  stated_total=Decimal("350000"))
    assert rule_audit(r2, *_totals(r2)) == []


def test_rule_harga_tidak_wajar():
    r = _receipt([_item("Beras 5kg", 1, 1000000)],
                 stated_total=Decimal("1000000"))
    kinds = [f["kind"] for f in rule_audit(r, *_totals(r))]
    assert "harga_tidak_wajar" in kinds
    # Harga wajar (ambang longgar) lolos.
    r2 = _receipt([_item("Beras 5kg", 1, 55000)],
                  stated_total=Decimal("55000"))
    assert rule_audit(r2, *_totals(r2)) == []


def test_rule_harga_barang_tak_dikenal_ambang_generik():
    r = _receipt([_item("Barang Antik Langka", 1, 2000000)],
                 stated_total=Decimal("2000000"))
    kinds = [f["kind"] for f in rule_audit(r, *_totals(r))]
    assert "harga_tidak_wajar" in kinds


def test_rule_confidence_rendah():
    r = _receipt([_item("Beras 5kg", 1, 55000)],
                 stated_total=Decimal("55000"), confidence=0.2)
    kinds = [f["kind"] for f in rule_audit(r, *_totals(r))]
    assert "confidence_rendah" in kinds


def test_rule_tanpa_item():
    r = _receipt([], stated_total=None, confidence=0.0)
    kinds = [f["kind"] for f in rule_audit(r, *_totals(r))]
    assert "confidence_rendah" in kinds


# --- Auditor + LLM (fake) --------------------------------------------------

class FakeGroq:
    def __init__(self, text=None, error=None):
        self.text = text
        self.error = error
        self.calls = 0

    def chat(self, messages, **kwargs):
        self.calls += 1
        if self.error is not None:
            raise self.error
        return {"text": self.text, "usage": {"total_tokens": 321}}


def _ok_receipt():
    return _receipt([_item("Beras 5kg", 1, 55000), _item("Minyak 1L", 2, 38000)],
                    stated_total=Decimal("131000"))


def test_auditor_llm_ok():
    fake = FakeGroq(json.dumps(
        {"verdict": "ok", "alasan": "semua item wajar", "flags": []}))
    audit = Auditor(client=fake).audit(_ok_receipt())
    assert audit["verdict"] == "ok"
    assert audit["source"] == "llm"
    assert audit["flags"] == []
    assert audit["usage"]["total_tokens"] == 321
    assert audit["computed_total"] == "131000.00"


def test_auditor_llm_veto_dengan_flag():
    fake = FakeGroq(json.dumps({
        "verdict": "veto", "alasan": "harga teh botol absurd",
        "flags": [{"kind": "harga_tidak_wajar",
                   "detail": "Teh Botol Rp 500.000 tidak masuk akal"}]}))
    r = _receipt([_item("Teh Botol Sosro", 1, 500000)],
                 stated_total=Decimal("500000"))
    audit = Auditor(client=fake).audit(r)
    assert audit["verdict"] == "veto"
    # Aturan juga menangkap harga 500rb untuk teh (ambang 20rb) -> 2 flag.
    kinds = [f["kind"] for f in audit["flags"]]
    assert kinds.count("harga_tidak_wajar") == 2
    assert {f["source"] for f in audit["flags"]} == {"rule", "llm"}


def test_auditor_llm_veto_tanpa_flag_dibuatkan_flag():
    fake = FakeGroq(json.dumps(
        {"verdict": "veto", "alasan": "pola struk mencurigakan", "flags": []}))
    audit = Auditor(client=fake).audit(_ok_receipt())
    assert audit["verdict"] == "veto"
    assert audit["flags"][0]["kind"] == "anomali_lain"
    assert audit["flags"][0]["source"] == "llm"


def test_auditor_llm_json_rusak_fallback_aturan():
    fake = FakeGroq("bukan json sama sekali {{{")
    audit = Auditor(client=fake).audit(_ok_receipt())
    assert audit["source"] == "fallback"
    assert audit["verdict"] == "ok"  # aturan lolos -> ok walau LLM rusak
    assert "JSON Auditor tidak valid" in (audit["error"] or "")


def test_auditor_llm_429_fallback_aturan(monkeypatch):
    monkeypatch.setattr("app.agents.auditor.call_with_retry",
                        lambda fn, **kw: (_ for _ in ()).throw(
                            GroqError("Groq HTTP 429", status_code=429)))
    fake = FakeGroq("{}")
    audit = Auditor(client=fake).audit(_ok_receipt())
    assert audit["source"] == "fallback"
    assert audit["verdict"] == "ok"
    assert audit["attempts"] == 3


def test_auditor_tanpa_groq_fallback_aturan(monkeypatch):
    monkeypatch.setenv("KASIRLENS_DISABLE_LLM", "1")
    audit = Auditor(client=None).audit(_ok_receipt())
    assert audit["source"] == "fallback"
    assert audit["verdict"] == "ok"
    assert "Groq tidak tersedia" in (audit["error"] or "")


def test_auditor_aturan_veto_walau_llm_ok():
    """Total salah HARUS veto meski LLM bilang ok (kode yang memutuskan)."""
    fake = FakeGroq(json.dumps(
        {"verdict": "ok", "alasan": "kelihatannya wajar", "flags": []}))
    r = _receipt([_item("Beras 5kg", 1, 55000)],
                 stated_total=Decimal("99999"))
    audit = Auditor(client=fake).audit(r)
    assert audit["verdict"] == "veto"
    assert audit["flags"][0]["kind"] == "total_tidak_cocok"


def test_auditor_run_menulis_ctx():
    fake = FakeGroq(json.dumps(
        {"verdict": "ok", "alasan": "wajar", "flags": []}))
    ctx = {"groq_client": fake, "computed_total": "131000.00",
           "stated_total": "131000.00", "reconciles": True}
    audit = Auditor().run(_ok_receipt(), ctx)
    assert ctx["auditor"] is audit
    assert audit["verdict"] == "ok"
