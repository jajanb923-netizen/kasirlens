"""Auditor — STUB Hari 1 (logika penuh Hari 3).

Cek silang (penalaran): total struk vs jumlah item (dihitung kode, Decimal);
harga vs ambang kewajaran; duplikasi item. Bila tidak cocok → veto → job
masuk antrean review manusia. Model: openai/gpt-oss-120b via Groq.
"""

from __future__ import annotations

from ..models import Receipt

MODEL = "openai/gpt-oss-120b"

# Prompt agen — DITULIS DALAM SPRINT (1 Des 2026), sesuai aturan Zyrelyx.
SYSTEM_PROMPT = (
    "Kamu Auditor untuk KasirLens, aplikasi buku kas warung Indonesia. "
    "Periksa hasil ekstraksi struk: (1) apakah total yang tertera masuk akal "
    "dibanding daftar item, (2) apakah ada harga satuan yang jauh di luar "
    "kewajaran pasar warung Indonesia (mis. beras Rp 100.000/kg), (3) apakah "
    "ada item duplikat yang mencurigakan. Kamu TIDAK menghitung total — "
    "total sudah dihitung kode. Jawab HANYA dengan JSON: "
    "{verdict: 'ok' | 'veto', alasan, flags: [...]}."
)


class Auditor:
    """Audit hasil ekstraksi; veto bila ada anomali."""

    model = MODEL

    def run(self, receipt: Receipt, ctx: dict | None = None) -> dict:
        """Hari 1: stub — kembalikan verdict 'ok' kosong, logika di Hari 3."""
        raise NotImplementedError(
            "Auditor.run belum diimplementasikan (Hari 3: Groq gpt-oss-120b + cek Decimal)"
        )
