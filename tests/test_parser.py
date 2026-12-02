"""Tes parser fallback berbasis aturan — struk & chat Bahasa Indonesia."""

from pathlib import Path

from app.models import CashAccount
from app.money import add, reconcile_total
from app.parser import parse_receipt_text

FIXTURES = Path(__file__).parent.parent / "data" / "sample_receipts"


def _load(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def test_struk_01_item_harga_total_cocok():
    receipt, info = parse_receipt_text(_load("struk_warung_01.txt"))
    assert receipt.store_name == "WARUNG BERKAH JAYA"
    assert receipt.date == "2026-12-02"
    assert len(receipt.items) == 5
    by_name = {it.name: it for it in receipt.items}
    assert by_name["Beras 5kg"].qty == 1
    assert by_name["Beras 5kg"].unit_price == 55000
    assert by_name["Minyak Goreng 1L"].qty == 2
    assert by_name["Minyak Goreng 1L"].unit_price == 38000
    assert by_name["Indomie Goreng"].qty == 5
    assert by_name["Indomie Goreng"].unit_price == 3500
    assert receipt.stated_total == 178500
    assert reconcile_total([it.subtotal for it in receipt.items],
                           receipt.stated_total) is True
    assert info["total_found"] is True


def test_struk_02_format_rp_dan_tanggal_indonesia():
    receipt, info = parse_receipt_text(_load("struk_warung_02.txt"))
    assert receipt.store_name == "TOKO KELONTONG SINAR PAGI"
    assert receipt.date == "2026-12-02"  # "2 Des 2026"
    assert len(receipt.items) == 4
    by_name = {it.name: it for it in receipt.items}
    # Angka varian "Surya 16" TIDAK boleh terbaca sebagai qty 16.
    assert by_name["Rokok Surya 16"].qty == 1
    assert by_name["Rokok Surya 16"].unit_price == 28000
    assert by_name["Gas LPG 3kg"].unit_price == 19000
    assert receipt.stated_total == 60000
    assert reconcile_total([it.subtotal for it in receipt.items],
                           receipt.stated_total) is True


def test_chat_orderan_hanya_segmen_berharga():
    receipt, info = parse_receipt_text(_load("chat_orderan_03.txt"))
    assert receipt.store_name is None
    assert len(receipt.items) == 3
    by_name = {it.name: it for it in receipt.items}
    assert by_name["Beras 5kg"].unit_price == 55000
    assert by_name["Minyak"].qty == 2
    assert by_name["Gula"].unit_price == 17500
    assert receipt.stated_total == 148500
    assert reconcile_total([it.subtotal for it in receipt.items],
                           receipt.stated_total) is True
    assert receipt.cash_account == CashAccount.TRANSFER


def test_format_rp_titik_ribuan_koma_desimal():
    receipt, _ = parse_receipt_text(
        "TOKO A\nKopi Rp 12.500,50\nGula 1x Rp 17.500\nTOTAL Rp 30.000,50")
    by_name = {it.name: it for it in receipt.items}
    assert by_name["Kopi"].unit_price == 12500.50
    assert by_name["Gula"].unit_price == 17500
    assert receipt.stated_total == 30000.50


def test_tanggal_iso_dan_slash():
    r1, _ = parse_receipt_text("TOKO A\n2026-12-02\nBeras 1x 55000\nTOTAL 55000")
    assert r1.date == "2026-12-02"
    r2, _ = parse_receipt_text("TOKO A\n02/12/2026\nBeras 1x 55000\nTOTAL 55000")
    assert r2.date == "2026-12-02"


def test_qty_tanpa_harga_tidak_jadi_item():
    # "beras 5 kg 1" tanpa harga: angka 1 bukan harga Rp 1 — harus dilewati.
    receipt, _ = parse_receipt_text(
        "Bu Siti: pesan beras 5 kg 1, minyak goreng 2\n"
        "Warung: Beras 5kg 1x 55000, Minyak 2x 38000. Total 131000")
    assert len(receipt.items) == 2
    names = [it.name for it in receipt.items]
    assert "Beras 5kg" in names and "Minyak" in names
    assert add(it.subtotal for it in receipt.items) == 131000


def test_struk_kosong_tanpa_item():
    receipt, _ = parse_receipt_text("Halo, apa kabar?")
    assert receipt.items == []
    assert receipt.stated_total is None
    assert receipt.confidence == 0.0
