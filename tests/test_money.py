"""Tes matematika uang (Decimal) — inti kebenaran angka KasirLens."""

from decimal import Decimal

import pytest

from app.money import add, format_idr, line_total, reconcile_total, to_decimal


def test_to_decimal_format_indonesia():
    assert to_decimal("Rp 12.500") == Decimal("12500.00")
    assert to_decimal("12.500,50") == Decimal("12500.50")
    assert to_decimal(12500) == Decimal("12500.00")
    assert to_decimal("0") == Decimal("0.00")


def test_to_decimal_invalid():
    with pytest.raises(ValueError):
        to_decimal("bukan-angka")


def test_add_tidak_pakai_float():
    # 0.1 + 0.2 dalam float = 0.30000000000000004; Decimal harus tepat.
    assert add(["0.10", "0.20"]) == Decimal("0.30")
    assert add(["12500", "3750.50", "250"]) == Decimal("16500.50")


def test_line_total():
    assert line_total(3, "12500") == Decimal("37500.00")
    assert line_total("2.5", "10000") == Decimal("25000.00")


def test_reconcile_total_cocok():
    assert reconcile_total(["12500", "3750", "250"], "16500") is True


def test_reconcile_total_tidak_cocok():
    # Total struk salah tulis 100 perak — Auditor harus veto.
    assert reconcile_total(["12500", "3750", "250"], "16600") is False


def test_format_idr():
    assert format_idr("12500") == "Rp 12.500"
    assert format_idr("12500.50") == "Rp 12.500,50"
