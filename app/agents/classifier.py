"""Classifier — STUB Hari 1 (logika penuh Hari 2).

Tiap item → kategori + akun kas (dagangan / operasional / utang).
Model: openai/gpt-oss-20b via Groq.
"""

from __future__ import annotations

from ..models import Category, Item

MODEL = "openai/gpt-oss-20b"

# Prompt agen — DITULIS DALAM SPRINT (1 Des 2026), sesuai aturan Zyrelyx.
SYSTEM_PROMPT = (
    "Kamu Classifier untuk KasirLens, aplikasi buku kas warung Indonesia. "
    "Klasifikasikan setiap item belanja ke satu kategori: 'dagangan' (stok "
    "untuk dijual lagi: beras, minyak, gula, rokok, mie, kopi), 'operasional' "
    "(listrik, gas, plastik, bensin, pulsa), 'utang' (barang yang dibeli "
    "pelanggan secara utang/bon), atau 'lainnya'. Jawab HANYA dengan JSON: "
    "daftar {nama, kategori}. Jangan mengubah harga atau menghitung total."
)


class Classifier:
    """Klasifikasikan item ke kategori + akun kas."""

    model = MODEL

    def run(self, item: Item, ctx: dict | None = None) -> Category:
        """Hari 1: stub — kembalikan 'lainnya', logika di Hari 2."""
        raise NotImplementedError(
            "Classifier.run belum diimplementasikan (Hari 2: Groq gpt-oss-20b)"
        )
