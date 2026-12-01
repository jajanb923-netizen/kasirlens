"""Extractor — STUB Hari 1 (logika penuh Hari 2).

Teks struk/chat → Receipt terstruktur (Pydantic) + confidence.
Model: openai/gpt-oss-20b via Groq. Output HARUS lolos validasi skema;
bila LLM gagal, pakai parser fallback berbasis aturan (Hari 2).
"""

from __future__ import annotations

from ..models import Receipt

MODEL = "openai/gpt-oss-20b"

# Prompt agen — DITULIS DALAM SPRINT (1 Des 2026), sesuai aturan Zyrelyx.
SYSTEM_PROMPT = (
    "Kamu Extractor untuk KasirLens, aplikasi buku kas warung Indonesia. "
    "Dari teks struk belanja atau chat orderan, ekstrak JSON terstruktur: "
    "nama toko, tanggal (YYYY-MM-DD bila ada), daftar item (nama, qty, "
    "harga satuan), dan total yang tertera di struk. JANGAN menghitung total "
    "sendiri — salin total yang tertera apa adanya. Bila ragu, isi confidence "
    "rendah (<0.5). Jawab HANYA dengan JSON yang valid."
)


class Extractor:
    """Ekstrak struk/chat menjadi Receipt."""

    model = MODEL

    def run(self, job: dict, ctx: dict | None = None) -> Receipt:
        """Hari 1: stub — kembalikan Receipt kosong, logika di Hari 2."""
        raise NotImplementedError(
            "Extractor.run belum diimplementasikan (Hari 2: Groq gpt-oss-20b + fallback)"
        )
