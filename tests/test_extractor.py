"""Tes Extractor — LLM (fake client) + fallback parser saat LLM gagal."""

import json

from app.agents.extractor import Extractor, _parse_llm_json, _validate_receipt
from app.groq_client import GroqError

STRUK = """WARUNG BERKAH JAYA
02/12/2026 09:15
Beras 5kg 1x 55000
Minyak Goreng 1L 2x 38000
TOTAL 131000"""


class FakeGroq:
    """Klien Groq palsu: kembalikan teks / lempar error sesuai skenario."""

    def __init__(self, text=None, error=None, usage=None):
        self.text = text
        self.error = error
        self.usage = usage or {"prompt_tokens": 10, "completion_tokens": 5,
                               "total_tokens": 15}
        self.calls = 0

    def chat(self, messages, **kwargs):
        self.calls += 1
        if self.error is not None:
            raise self.error
        return {"text": self.text, "usage": self.usage}


VALID_JSON = json.dumps({
    "store_name": "WARUNG BERKAH JAYA",
    "date": "2026-12-02",
    "items": [
        {"name": "Beras 5kg", "qty": 1, "unit_price": 55000, "confidence": 0.9},
        {"name": "Minyak Goreng 1L", "qty": 2, "unit_price": 38000,
         "confidence": 0.8},
    ],
    "stated_total": 131000,
    "cash_account": "tunai",
    "confidence": 0.85,
})


def test_llm_valid_json_lolos_skema():
    receipt, audit = Extractor(client=FakeGroq(text=VALID_JSON)).extract_text(STRUK)
    assert audit["source"] == "llm"
    assert receipt.store_name == "WARUNG BERKAH JAYA"
    assert receipt.date == "2026-12-02"
    assert len(receipt.items) == 2
    assert receipt.items[1].qty == 2
    assert receipt.items[1].unit_price == 38000
    assert receipt.stated_total == 131000
    assert receipt.items[0].subtotal == 55000  # subtotal dihitung kode
    assert audit["usage"]["total_tokens"] == 15


def test_llm_json_dalam_pagar_markdown():
    receipt, audit = Extractor(
        client=FakeGroq(text="```json\n" + VALID_JSON + "\n```")).extract_text(STRUK)
    assert audit["source"] == "llm"
    assert len(receipt.items) == 2


def test_llm_json_tidak_valid_jatuh_ke_fallback():
    receipt, audit = Extractor(
        client=FakeGroq(text="ini bukan json {")).extract_text(STRUK)
    assert audit["source"] == "fallback"
    assert audit["error"] is not None
    assert len(receipt.items) == 2  # parser aturan tetap dapat item
    assert receipt.items[0].name == "Beras 5kg"


def test_llm_skema_ditolak_jatuh_ke_fallback():
    bad = json.dumps({"store_name": "X", "items": [
        {"name": "", "qty": -1, "unit_price": -5}]})
    receipt, audit = Extractor(client=FakeGroq(text=bad)).extract_text(STRUK)
    assert audit["source"] == "fallback"
    assert len(receipt.items) == 2


def test_llm_item_sebagian_tidak_valid_dibuang():
    data = json.loads(VALID_JSON)
    data["items"].append({"name": "Rusak", "qty": 0, "unit_price": 100})
    receipt, audit = Extractor(
        client=FakeGroq(text=json.dumps(data))).extract_text(STRUK)
    assert audit["source"] == "llm"
    assert audit["dropped_items"] == 1
    assert len(receipt.items) == 2


def test_llm_429_retry_lalu_fallback_tanpa_gagal_total():
    fake = FakeGroq(error=GroqError("rate limit", status_code=429))
    receipt, audit = Extractor(client=fake).extract_text(STRUK)
    assert fake.calls == 3  # maks 3 percobaan (retry/backoff)
    assert audit["source"] == "fallback"
    assert len(receipt.items) == 2


def test_llm_401_tidak_di_retry_langsung_fallback():
    fake = FakeGroq(error=GroqError("unauthorized", status_code=401))
    receipt, audit = Extractor(client=fake).extract_text(STRUK)
    assert fake.calls == 1
    assert audit["source"] == "fallback"


def test_tanpa_klien_langsung_fallback(monkeypatch):
    monkeypatch.setenv("KASIRLENS_DISABLE_LLM", "1")
    receipt, audit = Extractor(client=None).extract_text(STRUK)
    assert audit["source"] == "fallback"
    assert len(receipt.items) == 2


def test_parse_llm_json_menolak_bukan_objek():
    import pytest

    with pytest.raises(ValueError):
        _parse_llm_json("[1, 2, 3]")


def test_validate_receipt_tanpa_item_valid():
    receipt, dropped = _validate_receipt({"items": [{"name": "x"}]})
    assert receipt is None
    assert dropped == 1
