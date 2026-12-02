"""Tes Classifier — kamus aturan + LLM batch (fake) + fallback per item."""

import json

from app.agents.classifier import (
    Classifier, classify_rule, detect_cash_account,
)
from app.groq_client import GroqError
from app.models import CashAccount, Category, Item


class FakeGroq:
    def __init__(self, text=None, error=None):
        self.text = text
        self.error = error
        self.calls = 0

    def chat(self, messages, **kwargs):
        self.calls += 1
        if self.error is not None:
            raise self.error
        return {"text": self.text, "usage": {"total_tokens": 20}}


def _items(*names):
    return [Item(name=n, qty=1, unit_price=1000) for n in names]


# --- kamus aturan -----------------------------------------------------------

def test_rule_dagangan():
    assert classify_rule("Beras 5kg") == Category.DAGANGAN
    assert classify_rule("Minyak Goreng 1L") == Category.DAGANGAN
    assert classify_rule("Rokok Surya 16") == Category.DAGANGAN
    assert classify_rule("Indomie Goreng") == Category.DAGANGAN
    assert classify_rule("Kopi Kapal Api") == Category.DAGANGAN
    assert classify_rule("Teh Botol Sosro") == Category.DAGANGAN


def test_rule_operasional():
    assert classify_rule("Gas LPG 3kg") == Category.OPERASIONAL
    assert classify_rule("Kantong Plastik 1 pack") == Category.OPERASIONAL
    assert classify_rule("Token Listrik 50rb") == Category.OPERASIONAL
    assert classify_rule("Pulsa Telkomsel") == Category.OPERASIONAL


def test_rule_lainnya_bila_tidak_dikenal():
    assert classify_rule("Barang Misterius XYZ") == Category.LAINNYA


def test_rule_utang_hanya_dari_konteks():
    assert classify_rule("Beras 5kg", context="Bu Ani bon beras 5kg") == Category.UTANG
    assert classify_rule("Beras 5kg", context="struk belanja biasa") == Category.DAGANGAN
    # Kata "bon" di NAMA barang saja tidak cukup (bukan konteks utang);
    # "Bon Cabe" tetap dagangan karena "cabe" kata kunci dagangan.
    assert classify_rule("Bon Cabe") == Category.DAGANGAN
    assert classify_rule("Bon Barang XYZ") == Category.LAINNYA


def test_detect_cash_account():
    assert detect_cash_account("bayar pakai QRIS ya") == CashAccount.QRIS
    assert detect_cash_account("nanti saya transfer ke BCA") == CashAccount.TRANSFER
    assert detect_cash_account("TOTAL 50000") == CashAccount.TUNAI


# --- LLM batch --------------------------------------------------------------

def test_batch_llm_memberi_semua_kategori():
    fake = FakeGroq(text=json.dumps({"hasil": [
        {"index": 0, "kategori": "dagangan"},
        {"index": 1, "kategori": "operasional"},
    ]}))
    result, audit = Classifier(client=fake).classify_batch(
        _items("Beras 5kg", "Gas LPG 3kg"), context="struk")
    assert audit["source"] == "llm"
    assert result[0] == Category.DAGANGAN
    assert result[1] == Category.OPERASIONAL
    assert audit["rule_fallback_count"] == 0


def test_batch_llm_sebagian_hilang_jatuh_ke_aturan():
    fake = FakeGroq(text=json.dumps({"hasil": [
        {"index": 0, "kategori": "dagangan"}]}))
    result, audit = Classifier(client=fake).classify_batch(
        _items("Beras 5kg", "Gas LPG 3kg"), context="struk")
    assert result[0] == Category.DAGANGAN
    assert result[1] == Category.OPERASIONAL  # fallback aturan
    assert audit["rule_fallback_count"] == 1


def test_batch_llm_kategori_tidak_dikenal_jatuh_ke_aturan():
    fake = FakeGroq(text=json.dumps({"hasil": [
        {"index": 0, "kategori": "makanan"},  # bukan enum -> ValueError
        {"index": 1, "kategori": "operasional"},
    ]}))
    result, audit = Classifier(client=fake).classify_batch(
        _items("Beras 5kg", "Gas LPG 3kg"), context="struk")
    assert result[0] == Category.DAGANGAN
    assert result[1] == Category.OPERASIONAL


def test_batch_llm_json_rusak_semua_ke_aturan():
    fake = FakeGroq(text="bukan json")
    result, audit = Classifier(client=fake).classify_batch(
        _items("Beras 5kg", "Gas LPG 3kg"), context="struk")
    assert audit["source"] == "fallback"
    assert result[0] == Category.DAGANGAN
    assert result[1] == Category.OPERASIONAL
    assert audit["rule_fallback_count"] == 2


def test_batch_llm_429_semua_ke_aturan():
    fake = FakeGroq(error=GroqError("rate limit", status_code=429))
    result, audit = Classifier(client=fake).classify_batch(
        _items("Beras 5kg"), context="struk")
    assert fake.calls == 3
    assert audit["source"] == "fallback"
    assert result[0] == Category.DAGANGAN


def test_run_satu_item_tanpa_jaringan():
    assert Classifier().run(Item(name="Gula Pasir", qty=1, unit_price=1000)) \
        == Category.DAGANGAN
