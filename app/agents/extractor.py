"""Extractor — teks struk/chat -> Receipt terstruktur (Pydantic) + confidence.

Model: openai/gpt-oss-20b via Groq (free tier). Output HARUS lolos validasi
skema app.models.Receipt; bila LLM gagal (429/5xx persisten, JSON tidak
valid, skema ditolak), pakai parser fallback berbasis aturan (app.parser)
— job TIDAK PERNAH gagal total hanya karena LLM.

Aturan uang: LLM DILARANG menghitung total — total hanya disalin dari
struk; penjumlahan tetap kode Decimal (app.money).
"""

from __future__ import annotations

import json
import re

from ..groq_client import GroqClient, GroqError, resolve_client
from ..models import Receipt
from ..parser import PARSER_CONFIDENCE, parse_receipt_text
from ..retry import call_with_retry

MODEL = "openai/gpt-oss-20b"
MAX_ATTEMPTS = 3

# Prompt agen — DITULIS DALAM SPRINT (1 Des 2026), sesuai aturan Zyrelyx.
SYSTEM_PROMPT = (
    "Kamu Extractor untuk KasirLens, aplikasi buku kas warung Indonesia. "
    "Dari teks struk belanja atau chat orderan, ekstrak JSON terstruktur: "
    "nama toko, tanggal (YYYY-MM-DD bila ada), daftar item (nama, qty, "
    "harga satuan), dan total yang tertera di struk. JANGAN menghitung total "
    "sendiri — salin total yang tertera apa adanya. Bila ragu, isi confidence "
    "rendah (<0.5). Jawab HANYA dengan JSON yang valid.\n\n"
    "Skema JSON yang WAJIB dipakai (angka boleh string, pakai format Indonesia "
    "atau polos, mis. \"55000\" atau \"Rp 55.000\"):\n"
    "{\n"
    '  "store_name": "WARUNG BERKAH JAYA",\n'
    '  "date": "2026-12-02",\n'
    '  "items": [{"name": "Beras 5kg", "qty": 1, "unit_price": 55000,'
    ' "confidence": 0.9}],\n'
    '  "stated_total": 178500,\n'
    '  "cash_account": "tunai",\n'
    '  "confidence": 0.9\n'
    "}\n"
    "Aturan: cash_account salah satu dari tunai/transfer/qris (default tunai; "
    "pilih transfer bila teks menyebut transfer/TF/BCA, qris bila menyebut "
    "QRIS). qty harus > 0, unit_price >= 0. Bila tanggal tidak ada, isi null. "
    "Bila total tidak tertera, isi null — JANGAN menjumlah item.\n"
    "PENTING — angka varian/ukuran kemasan BUKAN jumlah: 'Rokok Surya 16' "
    "artinya rokok varian 16 (qty 1, nama tetap 'Rokok Surya 16'), 'Gas LPG "
    "3kg' artinya tabung 3kg (qty 1, nama 'Gas LPG 3kg'), 'Beras 5kg' "
    "(qty 1, nama 'Beras 5kg'). qty hanya dari jumlah eksplisit: '2x', "
    "'2 pcs', atau kolom jumlah. Format 'NAMA Rp HARGA' tanpa 'x' selalu "
    "qty 1. Jangan pernah memecah nama barang menjadi nama + qty."
)

_FENCE = re.compile(r"```(?:json)?\s*(.*?)\s*```", re.DOTALL | re.IGNORECASE)


def _strip_fences(text: str) -> str:
    m = _FENCE.search(text.strip())
    return m.group(1) if m else text.strip()


def _parse_llm_json(text: str) -> dict:
    """Ambil objek JSON dari balasan LLM (toleran pagar ```json)."""
    cleaned = _strip_fences(text)
    data = json.loads(cleaned)
    if not isinstance(data, dict):
        raise ValueError("JSON LLM bukan objek")
    return data


def _validate_receipt(data: dict) -> tuple[Receipt | None, int]:
    """Validasi Receipt; item yang tidak valid dibuang satu per satu.

    Kembalikan (Receipt|None, jumlah_item_dibuang). None bila tidak ada
    satu pun item valid atau validasi tingkat Receipt gagal total.
    """
    raw_items = data.get("items") or []
    if not isinstance(raw_items, list):
        return None, 0
    valid_items, dropped = [], 0
    for raw in raw_items:
        if not isinstance(raw, dict):
            dropped += 1
            continue
        try:
            from ..models import Item

            valid_items.append(Item(**raw))
        except Exception:
            dropped += 1
    if not valid_items:
        return None, dropped
    data = dict(data)
    data["items"] = [it.model_dump() for it in valid_items]
    try:
        return Receipt(**data), dropped
    except Exception:
        return None, dropped


class Extractor:
    """Ekstrak struk/chat menjadi Receipt (LLM dulu, fallback aturan)."""

    model = MODEL

    def __init__(self, client: GroqClient | None = None):
        # None = resolve saat dipakai (env/surrogate); bila tetap None,
        # extract_text langsung memakai parser fallback.
        self.client = client

    def extract_text(self, text: str, *, client: GroqClient | None = None
                     ) -> tuple[Receipt, dict]:
        """Ekstrak teks -> (Receipt, audit).

        audit: source llm|fallback, model, attempts, delays, usage (token),
        error, dropped_items, parser_info.
        """
        groq = client if client is not None else self.client
        if groq is None:
            groq = resolve_client(self.model)
        audit: dict = {"source": "fallback", "model": self.model,
                       "attempts": 0, "delays": [], "usage": None,
                       "error": None, "dropped_items": 0, "parser_info": None}
        if groq is None:
            audit["error"] = "Groq tidak tersedia (tanpa kredensial)"
            receipt, info = parse_receipt_text(text)
            audit["parser_info"] = info
            return receipt, audit

        def _call():
            return groq.chat(
                [{"role": "system", "content": SYSTEM_PROMPT},
                 {"role": "user", "content": text}],
                model=self.model, max_tokens=2048, temperature=0.0,
                json_mode=True,
            )

        try:
            result, attempts, delays = call_with_retry(
                _call, max_attempts=MAX_ATTEMPTS)
        except GroqError as exc:
            audit.update({"attempts": MAX_ATTEMPTS, "error": str(exc)})
            receipt, info = parse_receipt_text(text)
            audit["parser_info"] = info
            return receipt, audit
        audit.update({"attempts": attempts, "delays": delays,
                      "usage": result.get("usage") or None})
        raw = result.get("text", "")
        if not raw.strip():
            audit["error"] = "LLM mengembalikan balasan kosong"
            receipt, info = parse_receipt_text(text)
            audit["parser_info"] = info
            return receipt, audit
        try:
            data = _parse_llm_json(raw)
        except (ValueError, json.JSONDecodeError) as exc:
            audit["error"] = f"JSON LLM tidak valid: {exc}"
            receipt, info = parse_receipt_text(text)
            audit["parser_info"] = info
            return receipt, audit
        receipt, dropped = _validate_receipt(data)
        audit["dropped_items"] = dropped
        if receipt is None:
            audit["error"] = "Skema Receipt ditolak (tidak ada item valid)"
            receipt, info = parse_receipt_text(text)
            audit["parser_info"] = info
            return receipt, audit
        audit["source"] = "llm"
        return receipt, audit

    def run(self, job: dict, ctx: dict | None = None) -> Receipt:
        """Kontrak agen: job dict (input_text/text) -> Receipt.

        Audit ditulis ke ctx["extractor"] bila ctx diberikan.
        """
        text = job.get("input_text") or job.get("text") or ""
        client = (ctx or {}).get("groq_client")
        receipt, audit = self.extract_text(text, client=client)
        if ctx is not None:
            ctx["extractor"] = audit
        return receipt
