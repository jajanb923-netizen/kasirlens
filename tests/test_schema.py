"""Tes validasi skema Pydantic — lapis pertama sebelum masuk blackboard."""

from decimal import Decimal

import pytest
from pydantic import ValidationError

from app.models import Category, Item, Receipt


def test_item_subtotal_dihitung_kode():
    item = Item(name="Beras 5kg", qty=2, unit_price="55000")
    assert item.subtotal == Decimal("110000.00")


def test_item_qty_harus_positif():
    with pytest.raises(ValidationError):
        Item(name="Gula", qty=0, unit_price="17000")


def test_item_harga_tidak_negatif():
    with pytest.raises(ValidationError):
        Item(name="Gula", qty=1, unit_price="-100")


def test_receipt_parse_total_indonesia():
    r = Receipt(items=[Item(name="Minyak 1L", qty=1, unit_price="38000")],
                stated_total="Rp 38.000")
    assert r.stated_total == Decimal("38000.00")


def test_receipt_default_kategori():
    item = Item(name="Kopi sachet", qty=10, unit_price="1500")
    assert item.category == Category.LAINNYA
