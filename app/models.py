"""Skema Pydantic — kontrak data antar agen dan API.

Semua nominal uang: Decimal (2 desimal, IDR). Validasi skema di sini adalah
lapis pertama sebelum data masuk blackboard ledger.
"""

from __future__ import annotations

from decimal import Decimal
from enum import Enum
from typing import List, Literal, Optional

from pydantic import BaseModel, Field, field_validator

from .money import to_decimal


class JobStatus(str, Enum):
    QUEUED = "queued"
    EXTRACTING = "extracting"
    CLASSIFYING = "classifying"
    AUDITING = "auditing"
    DONE = "done"
    REVIEW = "review"
    FAILED = "failed"


class Category(str, Enum):
    DAGANGAN = "dagangan"        # pembelian stok dagangan
    OPERASIONAL = "operasional"  # listrik, gas, plastik, dll.
    UTANG = "utang"              # utang pelanggan / piutang
    LAINNYA = "lainnya"


class CashAccount(str, Enum):
    TUNAI = "tunai"
    TRANSFER = "transfer"
    QRIS = "qris"


class Item(BaseModel):
    """Satu baris item dari struk/chat. Subtotal DIHITUNG kode, bukan LLM."""

    name: str = Field(..., min_length=1, description="Nama barang")
    qty: Decimal = Field(..., gt=0, description="Jumlah")
    unit_price: Decimal = Field(..., ge=0, description="Harga satuan (IDR)")
    category: Category = Category.LAINNYA
    confidence: float = Field(0.0, ge=0.0, le=1.0)

    @field_validator("qty", "unit_price", mode="before")
    @classmethod
    def _to_decimal(cls, value):
        return to_decimal(value)

    @property
    def subtotal(self) -> Decimal:
        from .money import line_total

        return line_total(self.qty, self.unit_price)


class Receipt(BaseModel):
    """Hasil ekstraksi satu struk/chat — output Extractor, input Classifier."""

    store_name: Optional[str] = None
    date: Optional[str] = None  # YYYY-MM-DD bila diketahui
    items: List[Item] = Field(default_factory=list)
    stated_total: Optional[Decimal] = None  # total yang tertera di struk
    cash_account: CashAccount = CashAccount.TUNAI
    confidence: float = Field(0.0, ge=0.0, le=1.0)

    @field_validator("stated_total", mode="before")
    @classmethod
    def _total_to_decimal(cls, value):
        return None if value is None else to_decimal(value)


class IntakeRequest(BaseModel):
    """Body POST /api/intake (teks struk/chat)."""

    text: str = Field(..., min_length=1, description="Teks struk atau chat orderan")
    source: str = Field("text", description="text | chat | photo")
    date: Optional[str] = None


class JobOut(BaseModel):
    job_id: str
    status: JobStatus
    source: str
    audit_trail: dict = Field(default_factory=dict)
    error: Optional[str] = None


class LedgerEntryOut(BaseModel):
    id: int
    job_id: str
    date: str
    kind: str  # masuk | keluar
    category: str
    account: str
    description: str
    amount: str  # Decimal sebagai string, 2 desimal


class ReviewItemOut(BaseModel):
    flag_id: int
    job_id: str
    kind: str
    detail: str
    status: str
    computed_total: Optional[str] = None  # jumlah item (Decimal kode)
    stated_total: Optional[str] = None    # total tertera di struk


class ReviewResolveRequest(BaseModel):
    """Body POST /api/review/{id}/resolve — keputusan manusia atas veto.

    decision "setuju"   : auditor benar, total hitung-ulang kode dipakai —
                          ledger ditulis dari item yang tersimpan.
    decision "koreksi"  : manusia mengoreksi; wajib sertakan SATU dari:
                          - items: daftar item pengganti (divalidasi Item,
                            subtotal dihitung ulang kode), atau
                          - corrected_total: total akhir yang benar (satu
                            entri ledger agregat sebesar nilai itu).
    note (opsional): alasan keputusan, dicatat di jejak audit.
    """

    decision: Literal["setuju", "koreksi"]
    corrected_total: Optional[Decimal] = None
    items: Optional[List[Item]] = None
    note: Optional[str] = None

    @field_validator("corrected_total", mode="before")
    @classmethod
    def _total_to_decimal(cls, value):
        return None if value is None else to_decimal(value)


class ReviewResolveOut(BaseModel):
    flag_id: int
    job_id: str
    decision: str
    status: str  # status job setelah resolusi ("done")
    ledger_entries: List[LedgerEntryOut] = Field(default_factory=list)
    resolution: str
