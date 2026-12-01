"""Reporter — STUB Hari 1 (logika penuh Hari 3).

Deterministik: hitung total harian dari ledger (Decimal) + ringkasan Bahasa
Indonesia (gpt-oss-20b hanya merangkai kata, TIDAK menghitung angka).
"""

from __future__ import annotations

from ..money import add

MODEL = "openai/gpt-oss-20b"

# Prompt agen — DITULIS DALAM SPRINT (1 Des 2026), sesuai aturan Zyrelyx.
SYSTEM_PROMPT = (
    "Kamu Reporter untuk KasirLens, aplikasi buku kas warung Indonesia. "
    "Susun laporan harian Bahasa Indonesia dari angka yang SUDAH dihitung "
    "kode (total pemasukan, total pengeluaran, item terlaris, flag anomali). "
    "JANGAN menghitung ulang atau mengubah angka apa pun — gunakan angka "
    "yang diberikan persis apa adanya. Bahasa santai, jelas, untuk pemilik warung."
)


class Reporter:
    """Susun laporan harian dari ledger (angka dari kode, kata dari LLM)."""

    model = MODEL

    def daily_totals(self, entries: list[dict]) -> dict:
        """Hitung total pemasukan/pengeluaran dari entri ledger (Decimal)."""
        masuk = add(e["amount"] for e in entries if e["kind"] == "masuk")
        keluar = add(e["amount"] for e in entries if e["kind"] == "keluar")
        return {
            "pemasukan": str(masuk),
            "pengeluaran": str(keluar),
            "saldo": str(masuk - keluar),
        }

    def run(self, entries: list[dict], ctx: dict | None = None) -> str:
        """Hari 1: stub — kembalikan ringkasan deterministik, narasi LLM di Hari 3."""
        raise NotImplementedError(
            "Reporter.run belum diimplementasikan (Hari 3: ringkasan deterministik + 20b)"
        )
