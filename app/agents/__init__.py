"""Agen KasirLens — stub Hari 1. Interface dikunci; logika di Hari 2–3.

Kontrak umum: setiap agen punya `run(job, ctx) -> dict` dan TIDAK PERNAH
menghitung total uang — penjumlahan selalu lewat `app.money` (Decimal).
"""

from .extractor import Extractor
from .classifier import Classifier
from .auditor import Auditor
from .reporter import Reporter

__all__ = ["Extractor", "Classifier", "Auditor", "Reporter"]
