"""Classifier — tiap item -> kategori + akun kas.

Model: openai/gpt-oss-20b via Groq (satu panggilan batch untuk semua item).
Bila LLM gagal / tidak memberi kategori / kategori tidak dikenal, tiap item
jatuh ke klasifikasi berbasis aturan (kamus kata kunci Bahasa Indonesia) —
job TIDAK PERNAH gagal total hanya karena LLM.

Kategori (enum Category di models.py): dagangan, operasional, utang, lainnya.
Akun kas dideteksi dari teks (tunai/transfer/qris) — deterministik, bukan LLM.
"""

from __future__ import annotations

import json
import re

from ..groq_client import GroqClient, GroqError, resolve_client
from ..models import CashAccount, Category, Item
from ..retry import call_with_retry

MODEL = "openai/gpt-oss-20b"
MAX_ATTEMPTS = 3

# Prompt agen — DITULIS DALAM SPRINT (1 Des 2026), sesuai aturan Zyrelyx.
SYSTEM_PROMPT = (
    "Kamu Classifier untuk KasirLens, aplikasi buku kas warung Indonesia. "
    "Klasifikasikan setiap item belanja ke satu kategori: 'dagangan' (stok "
    "untuk dijual lagi: beras, minyak, gula, rokok, mie, kopi), 'operasional' "
    "(listrik, gas, plastik, bensin, pulsa), 'utang' (barang yang dibeli "
    "pelanggan secara utang/bon), atau 'lainnya'. Jawab HANYA dengan JSON: "
    "daftar {nama, kategori}. Jangan mengubah harga atau menghitung total.\n\n"
    "Format jawaban (index sesuai urutan item yang diberikan):\n"
    '{"hasil": [{"index": 0, "kategori": "dagangan"},'
    ' {"index": 1, "kategori": "operasional"}]}\n'
    "Bila konteks menyebut bon/utang untuk suatu item, kategorinya 'utang'. "
    "Contoh: beras/minyak/gula/rokok/mie/kopi/teh botol/sabun -> dagangan; "
    "gas LPG/kantong plastik/token listrik/pulsa/bensin -> operasional."
)

# Kamus kata kunci fallback (aturan, Bahasa Indonesia).
DAGANGAN_KEYWORDS = [
    "beras", "minyak", "gula", "rokok", "mie", "mi ", "kopi", "teh", "susu",
    "telur", "tepung", "garam", "kecap", "saus", "sambal", "sabun", "sampo",
    "odol", "pasta gigi", "sikat gigi", "deterjen", "biskuit", "snack",
    "chiki", "permen", "coklat", "aqua", "air mineral", "minuman", "soda",
    "sirup", "sarden", "kornet", "indomie", "supermie", "sarimi", "surya",
    "sampoerna", "djarum", "gudang garam", "marlboro", "kretek", "mentega",
    "margarin", "keju", "roti", "kerupuk", "kacang", "bawang", "cabai",
    "cabe", "tomat", "sayur", "buah", "apel", "jeruk", "pisang", "ayam",
    "daging", "ikan", "tahu", "tempe", "santan", "kara", "bumbu", "masako",
    "royco", "sasa", "micin", "tissue", "tisu", "pampers", "popok",
    "pembalut", "gula merah", "gula pasir", "minyak goreng", "kopi kapal",
    "teh botol", "sosro", "lifebuoy", "rinso", "sunlight", "daia",
]
OPERASIONAL_KEYWORDS = [
    "listrik", "token listrik", "pln", "gas", "elpiji", "lpg", "plastik",
    "kresek", "kantong plastik", "bensin", "solar", "pertamax", "pertalite",
    "pulsa", "voucher", "kuota", "internet", "wifi", "sewa", "ongkir",
    "ongkos", "parkir", "pdam", "iuran", "retribusi", "servis", "service",
    "reparasi", "oli", "lampu", "bohlam", "baterai", "batre", "lakban",
    "selotip", "spidol", "pulpen", "kertas", "nota", "struk", "printer",
    "tinta", "air galon", "galon",
]
UTANG_WORDS = [
    "bon", "utang", "ngutang", "hutang", "piutang", "kasbon",
    "bayar nanti", "dicatat dulu", "tempo", "ngebon",
]

_FENCE = re.compile(r"```(?:json)?\s*(.*?)\s*```", re.DOTALL | re.IGNORECASE)


def classify_rule(name: str, context: str = "") -> Category:
    """Klasifikasi deterministik berbasis kata kunci.

    Utang hanya dari KONTEKS (teks struk/chat menyebut bon/utang), bukan
    dari nama barang — "beras" yang dibon tetap beras, tapi kategorinya utang.
    """
    low_name = f" {name.lower()} "
    low_ctx = context.lower()
    if any(w in low_ctx for w in UTANG_WORDS):
        return Category.UTANG
    if any(kw in low_name for kw in OPERASIONAL_KEYWORDS):
        return Category.OPERASIONAL
    if any(kw in low_name for kw in DAGANGAN_KEYWORDS):
        return Category.DAGANGAN
    return Category.LAINNYA


def detect_cash_account(text: str) -> CashAccount:
    """Akun kas dari petunjuk teks — deterministik (bukan LLM)."""
    low = text.lower()
    if "qris" in low or "scan qr" in low:
        return CashAccount.QRIS
    if any(w in low for w in ("transfer", "tf ", "bca", "mandiri", "bri",
                              "dana", "ovo", "gopay", "rekening")):
        return CashAccount.TRANSFER
    return CashAccount.TUNAI


class Classifier:
    """Klasifikasikan item ke kategori + akun kas (LLM batch, fallback aturan)."""

    model = MODEL

    def __init__(self, client: GroqClient | None = None):
        self.client = client

    def classify_batch(self, items: list[Item], context: str = "",
                       *, client: GroqClient | None = None
                       ) -> tuple[dict[int, Category], dict]:
        """Klasifikasikan semua item sekaligus -> ({index: Category}, audit).

        Item yang tidak dikembalikan LLM / kategorinya tidak dikenal jatuh
        ke classify_rule satu per satu.
        """
        audit: dict = {"source": "fallback", "model": self.model,
                       "attempts": 0, "delays": [], "usage": None,
                       "error": None, "rule_fallback_count": 0}
        result: dict[int, Category] = {}
        if not items:
            return result, audit
        groq = client if client is not None else self.client
        if groq is None:
            groq = resolve_client(self.model)
        if groq is None:
            audit["error"] = "Groq tidak tersedia (tanpa kredensial)"
            for i, it in enumerate(items):
                result[i] = classify_rule(it.name, context)
            audit["rule_fallback_count"] = len(items)
            return result, audit

        listing = "\n".join(f"{i}. {it.name}" for i, it in enumerate(items))
        user_prompt = (
            "Klasifikasikan item-item berikut. Konteks struk/chat:\n"
            f"{context[:1000]}\n\nItem:\n{listing}"
        )

        def _call():
            return groq.chat(
                [{"role": "system", "content": SYSTEM_PROMPT},
                 {"role": "user", "content": user_prompt}],
                model=self.model, max_tokens=1024, temperature=0.0,
                json_mode=True,
            )

        try:
            resp, attempts, delays = call_with_retry(
                _call, max_attempts=MAX_ATTEMPTS)
        except GroqError as exc:
            audit.update({"attempts": MAX_ATTEMPTS, "error": str(exc)})
            for i, it in enumerate(items):
                result[i] = classify_rule(it.name, context)
            audit["rule_fallback_count"] = len(items)
            return result, audit
        audit.update({"attempts": attempts, "delays": delays,
                      "usage": resp.get("usage") or None})
        llm_map: dict[int, Category] = {}
        try:
            raw = resp.get("text", "").strip()
            m = _FENCE.search(raw)
            data = json.loads(m.group(1) if m else raw)
            for entry in data.get("hasil", []):
                idx = int(entry["index"])
                cat = Category(str(entry["kategori"]).strip().lower())
                if 0 <= idx < len(items):
                    llm_map[idx] = cat
            audit["source"] = "llm"
        except (ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:
            audit["error"] = f"JSON klasifikasi tidak valid: {exc}"
        for i, it in enumerate(items):
            if i in llm_map:
                result[i] = llm_map[i]
            else:
                result[i] = classify_rule(it.name, context)
                audit["rule_fallback_count"] += 1
        return result, audit

    def run(self, item: Item, ctx: dict | None = None) -> Category:
        """Kontrak agen (satu item): klasifikasi aturan deterministik.

        Jalur LLM batch dipakai pipeline via classify_batch; run() satu item
        sengaja tanpa jaringan agar selalu tersedia (dipakai tes + fallback).
        """
        context = (ctx or {}).get("context", "")
        return classify_rule(item.name, context)
