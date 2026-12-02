"""Parser fallback berbasis aturan — struk/chat Bahasa Indonesia -> Receipt.

Dipakai bila Extractor LLM gagal (Groq 429/5xx persisten, JSON tidak valid,
skema ditolak). Deterministik, tanpa jaringan, tanpa biaya.

Format yang dikenali:
  - "Beras 5kg 1x 55000" / "Indomie Goreng 5x 3500" (nama [ukuran] qty x harga)
  - "Rokok Surya 16 Rp 28.000" / "Gula Merah 1 kg Rp 12.000" (nama Rp harga)
  - "Teh Botol Sosro 5000" (nama + harga, qty 1)
  - "TOTAL Rp 131.000" / "Total 148500" (total tertera, baris terakhir menang;
    klausul total di tengah baris chat dipotong, sisa baris tetap diparse)
  - Tanggal: 02/12/2026, 02-12-2026, 2 Des 2026, 2026-12-02
  - Chat: "[09:02] Bu Siti: ..." (prefix waktu/pengirim dibuang), segmen
    dipisah koma — hanya segmen BERHARGA yang jadi item (tanpa harga,
    baris tidak bisa masuk ledger; dicatat di audit, bukan ditebak).
  - Pengaman: harga satuan < Rp 100 ditolak (mencegah "beras 5 kg 1"
    terbaca sebagai harga Rp 1); baris yang mengandung tanggal dilewati.

Semua nominal lewat app.money.to_decimal (format Rp/titik ribuan/koma
desimal). Confidence parser: 0.45 (aturan, bukan LLM).
"""

from __future__ import annotations

import re
from decimal import Decimal

from .models import CashAccount, Item, Receipt
from .money import to_decimal

PARSER_CONFIDENCE = 0.45
MIN_PRICE_IDR = Decimal("100")

# --- pola baris item (urutan penting: Rp dulu, baru qty-harga) ---------------
# "Beras 5kg 1x 55000" — nama boleh mengandung ukuran (5kg), lalu qty x harga.
_RE_QTY_X_PRICE = re.compile(
    r"^(?P<name>.+?)\s+(?P<qty>\d+(?:[.,]\d+)?)\s*[xX×]\s*(?:Rp\s*)?"
    r"(?P<price>[\d][\d.,]*)\s*$"
)
# "Rokok Surya 16 Rp 28.000" — nama + Rp + harga, qty 1. (Sebelum pola
# qty-harga, supaya angka varian "Surya 16" tidak terbaca sebagai qty 16.)
_RE_RP_PRICE = re.compile(
    r"^(?P<name>.+?)\s+Rp\s*(?P<price>[\d][\d.,]*)\s*$", re.IGNORECASE
)
# "Gula Pasir 1 kg 17500" / "Indomie Goreng 5 3500" — nama qty harga.
_RE_QTY_PRICE = re.compile(
    r"^(?P<name>.+?)\s+(?P<qty>\d+(?:[.,]\d+)?)\s*"
    r"(?:kg|gr|gram|liter|lt|l|pcs|pack|bungkus|botol|kaleng|sachet|dus|box)?\s+"
    r"(?:Rp\s*)?(?P<price>[\d][\d.,]*)\s*$"
)
# "Teh Botol Sosro 5000" — nama + harga, qty 1.
_RE_NAME_PRICE = re.compile(
    r"^(?P<name>.+?)\s+(?P<price>\d[\d.,]*)\s*$"
)

_RE_TOTAL = re.compile(
    r"(total|jumlah|grand\s*total|subtotal)\w*\s*:?\s*(?:Rp\s*)?([\d][\d.,]*)",
    re.IGNORECASE,
)
_RE_DATE_ISO = re.compile(r"(?P<y>\d{4})-(?P<m>\d{2})-(?P<d>\d{2})")
_RE_DATE_SLASH = re.compile(r"(?P<d>\d{1,2})[/-](?P<m>\d{1,2})[/-](?P<y>\d{4})")
_BULAN_ID = {
    "jan": 1, "januari": 1, "feb": 2, "februari": 2, "mar": 3, "maret": 3,
    "apr": 4, "april": 4, "mei": 5, "jun": 6, "juni": 6, "jul": 7, "juli": 7,
    "agu": 8, "agustus": 8, "sep": 9, "september": 9, "okt": 10, "oktober": 10,
    "nov": 11, "november": 11, "des": 12, "desember": 12,
}
_RE_DATE_ID = re.compile(
    r"(?P<d>\d{1,2})\s+(?P<mon>[A-Za-z]+)\s+(?P<y>\d{4})"
)
# "[09:02] Bu Siti: pesan..." -> buang prefix waktu + pengirim.
_RE_CHAT_PREFIX = re.compile(r"^\[\d{1,2}:\d{2}\]\s*[^:]+:\s*")
# "Siap Bu. Beras 5kg ..." -> buang sapaan pembuka sebelum item pertama.
_RE_CHAT_LEAD = re.compile(
    r"^(siap|oke|ok|baik|ya|iya)\b[^,]{0,40}?[.,]\s*", re.IGNORECASE
)
# "... 17500. ya Bu" -> buang ekor sapaan setelah harga.
_RE_TAIL_YA = re.compile(r"\s+ya(\s+(bu|pak|kak|bang))?\.?\s*$", re.IGNORECASE)
# Baris yang bukan item: sapaan, pembayaran, terima kasih, alamat.
_RE_SKIP = re.compile(
    r"^(terima kasih|thanks|kasir\s*:|no\.?\s*:|telp|telepon|alamat|"
    r"npwp|kembali|tunai|bayar|qris|transfer|kembalian|selamat|"
    r"pagi|siang|sore|malam|halo|hai|oke|ok|siap|baik|ya|iya)\b",
    re.IGNORECASE,
)


def _has_date(line: str) -> bool:
    return bool(
        _RE_DATE_ISO.search(line)
        or _RE_DATE_SLASH.search(line)
        or _RE_DATE_ID.search(line)
    )


def _parse_date(text: str) -> str | None:
    m = _RE_DATE_ISO.search(text)
    if m:
        return f"{m.group('y')}-{m.group('m')}-{m.group('d')}"
    m = _RE_DATE_SLASH.search(text)
    if m:
        return f"{m.group('y')}-{int(m.group('m')):02d}-{int(m.group('d')):02d}"
    m = _RE_DATE_ID.search(text)
    if m:
        mon = _BULAN_ID.get(m.group("mon").lower())
        if mon:
            return f"{m.group('y')}-{mon:02d}-{int(m.group('d')):02d}"
    return None


def _make_item(name: str, qty: str, price: str) -> Item | None:
    """Bangun Item; tolak harga < Rp 100 (angka qty yang tersamar harga)."""
    try:
        unit_price = to_decimal(price)
    except ValueError:
        return None
    if unit_price < MIN_PRICE_IDR:
        return None
    name = name.strip(" .")
    if len(name) < 2:
        return None
    return Item(name=name, qty=to_decimal(qty), unit_price=unit_price,
                confidence=PARSER_CONFIDENCE)


def _parse_line_item(line: str) -> Item | None:
    """Satu baris/segmen -> Item, atau None bila bukan baris item."""
    m = _RE_QTY_X_PRICE.match(line)
    if m:
        return _make_item(m.group("name"), m.group("qty"), m.group("price"))
    m = _RE_RP_PRICE.match(line)
    if m:
        return _make_item(m.group("name"), "1", m.group("price"))
    m = _RE_QTY_PRICE.match(line)
    if m:
        return _make_item(m.group("name"), m.group("qty"), m.group("price"))
    m = _RE_NAME_PRICE.match(line)
    if m:
        return _make_item(m.group("name"), "1", m.group("price"))
    return None


def _clean_line(raw: str) -> str:
    line = _RE_CHAT_PREFIX.sub("", raw).strip()
    line = _RE_CHAT_LEAD.sub("", line).strip()
    # "Warung: Beras 5kg ..." (tanpa prefix [jam]) -> buang nama pengirim.
    # Jangan sentuh baris total ("TOTAL: ...") atau awalan berangka/tanggal.
    if not re.match(r"^(total|jumlah|grand)", line, re.IGNORECASE):
        line = re.sub(r"^[A-Za-z][A-Za-z ]{0,25}:\s*", "", line, count=1).strip()
    return line


def parse_receipt_text(text: str) -> tuple[Receipt, dict]:
    """Parse teks struk/chat -> (Receipt, info audit parser).

    info berisi: lines_skipped (baris tanpa harga yang dilewati),
    total_found (apakah total ditemukan), store_detected.
    """
    lines = [_clean_line(ln) for ln in text.splitlines()]
    lines = [ln for ln in lines if ln]
    info: dict = {"lines_skipped": [], "total_found": False,
                  "store_detected": None}

    store_name: str | None = None
    stated_total: Decimal | None = None
    items: list[Item] = []

    for idx, line in enumerate(lines):
        # Klausul total dipotong dari baris; sisanya tetap diparse sebagai
        # item (kasus baris chat "Beras 5kg 1x 55000, ... Total 148500").
        total_m = _RE_TOTAL.search(line)
        if total_m:
            try:
                stated_total = to_decimal(total_m.group(2))
                info["total_found"] = True
            except ValueError:
                pass
            line = _RE_TOTAL.sub("", line, count=1).strip()
            line = _RE_TAIL_YA.sub("", line).strip(" .")
            if not line:
                continue
        if _has_date(line):
            continue
        if idx == 0 and not any(ch.isdigit() for ch in line) and len(line) >= 3:
            # Baris pertama tanpa angka = nama toko (WARUNG/TOKO/...).
            store_name = line
            info["store_detected"] = line
            continue
        if _RE_SKIP.match(line):
            continue
        # Chat: satu baris bisa berisi beberapa segmen dipisah koma.
        # Koma desimal ("12.500,50") BUKAN pemisah: pisah hanya pada koma
        # yang tidak diikuti digit.
        segments = ([s.strip() for s in re.split(r",(?!\d)", line)]
                    if "," in line else [line])
        parsed_any = False
        for seg in segments:
            if not seg or _RE_TOTAL.search(seg):
                continue
            item = _parse_line_item(seg)
            if item is not None:
                items.append(item)
                parsed_any = True
        if not parsed_any and not _RE_SKIP.match(line):
            info["lines_skipped"].append(line)

    date = _parse_date(text)
    receipt = Receipt(
        store_name=store_name,
        date=date,
        items=items,
        stated_total=stated_total,
        cash_account=_detect_cash_account(text),
        confidence=PARSER_CONFIDENCE if items else 0.0,
    )
    return receipt, info


def _detect_cash_account(text: str) -> CashAccount:
    low = text.lower()
    if "qris" in low or "scan qr" in low:
        return CashAccount.QRIS
    if any(w in low for w in ("transfer", "tf ", "bca", "mandiri",
                              "bri", "dana", "ovo", "gopay", "rekening")):
        return CashAccount.TRANSFER
    return CashAccount.TUNAI
