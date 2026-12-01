"""Money helpers — SEMUA penjumlahan uang lewat modul ini (Decimal, IDR).

Aturan: nominal disimpan sebagai string Decimal 2 desimal. LLM dilarang
menghitung total; total selalu dihitung ulang kode sebelum tulis ledger.
"""

from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

CENT = Decimal("0.01")


def to_decimal(value) -> Decimal:
    """Parse nominal apa pun (str/int/float/Decimal) jadi Decimal 2 desimal.

    Menerima format Indonesia: 'Rp 12.500', '12500', '12.500,50'.
    """
    if isinstance(value, Decimal):
        dec = value
    elif isinstance(value, int):
        dec = Decimal(value)
    elif isinstance(value, float):
        dec = Decimal(str(value))
    else:
        s = str(value).strip()
        s = s.replace("Rp", "").replace("rp", "").strip()
        # Format Indonesia: titik = ribuan, koma = desimal.
        # Bila ada koma: semua titik adalah ribuan.
        # Bila tanpa koma: titik adalah ribuan HANYA bila kelompok terakhir
        # tepat 3 digit ("12.500" -> 12500); bila 1-2 digit, itu desimal
        # ("0.10" -> 0.10, "12500.50" -> 12500.50).
        if "," in s:
            s = s.replace(".", "").replace(",", ".")
        elif "." in s:
            last = s.rsplit(".", 1)[1]
            if len(last) == 3:
                s = s.replace(".", "")
        try:
            dec = Decimal(s)
        except InvalidOperation as exc:
            raise ValueError(f"Nominal tidak valid: {value!r}") from exc
    return dec.quantize(CENT, rounding=ROUND_HALF_UP)


def add(amounts) -> Decimal:
    """Jumlahkan daftar nominal (Decimal-aman)."""
    total = Decimal("0.00")
    for amount in amounts:
        total += to_decimal(amount)
    return total.quantize(CENT, rounding=ROUND_HALF_UP)


def line_total(qty, unit_price) -> Decimal:
    """Subtotal satu baris item: qty * harga satuan."""
    return (to_decimal(qty) * to_decimal(unit_price)).quantize(
        CENT, rounding=ROUND_HALF_UP
    )


def reconcile_total(item_subtotals, stated_total, tolerance="0.01") -> bool:
    """Cek apakah jumlah item cocok dengan total yang tertera di struk.

    Mengembalikan True bila selisih <= toleransi. Dipakai Auditor (kode,
    bukan LLM) untuk mem-veto struk yang totalnya tidak cocok.
    """
    computed = add(item_subtotals)
    stated = to_decimal(stated_total)
    return abs(computed - stated) <= to_decimal(tolerance)


def format_idr(amount) -> str:
    """Format Decimal jadi 'Rp 12.500' (tanpa desimal bila bulat)."""
    dec = to_decimal(amount)
    if dec == dec.to_integral_value():
        return "Rp " + f"{int(dec):,}".replace(",", ".")
    return "Rp " + f"{dec:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
