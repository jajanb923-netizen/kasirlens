"""Auditor — cek silang hasil ekstraksi (penalaran + aturan deterministik).

Model: openai/gpt-oss-120b via Groq (free tier). LLM HANYA menilai
kewajaran (harga di luar pasar, pola aneh) — total TIDAK PERNAH dihitung
LLM: total hitung-ulang kode (Decimal, app.money) selalu jadi pembanding
dan sumber veto deterministik.

Alur audit (audit() / run()):
  1. Cek aturan deterministik (selalu jalan, tanpa jaringan):
     - total_tidak_cocok : jumlah item (Decimal) != total tertera
     - item_duplikat     : nama item yang sama muncul 2x atau lebih
     - qty_tidak_wajar   : qty > 100 (borongan di luar skala warung)
     - harga_tidak_wajar : harga satuan di atas ambang kewajaran warung
     - confidence_rendah : confidence ekstraksi < 0.4 (termasuk 0 item)
  2. Penilaian LLM (gpt-oss-120b, JSON): veto tambahan + alasan Bahasa
     Indonesia. Bila LLM gagal (429/5xx persisten, JSON rusak, skema
     ditolak) -> verdict murni dari aturan (source "fallback"), job tetap
     jalan — Auditor TIDAK PERNAH menggagalkan pipeline sendirian.
  3. Verdict "veto" bila ada flag apa pun (aturan atau LLM) -> pipeline
     menahan job ke antrean review manusia, TIDAK masuk ledger.

Ambang harga sengaja LONGGAR (batas atas pasar warung, bukan harga pas):
tujuannya menangkap kesalahan baca yang absurd (mis. beras Rp 1.000.000),
bukan menghakimi harga yang sedikit mahal.
"""

from __future__ import annotations

import json
import re
from decimal import Decimal

from ..groq_client import GroqClient, GroqError, resolve_client
from ..models import Receipt
from ..money import add, line_total, reconcile_total, to_decimal
from ..retry import call_with_retry

MODEL = "openai/gpt-oss-120b"
MAX_ATTEMPTS = 3

# Prompt agen — DITULIS DALAM SPRINT (1 Des 2026), sesuai aturan Zyrelyx.
SYSTEM_PROMPT = (
    "Kamu Auditor untuk KasirLens, aplikasi buku kas warung Indonesia. "
    "Periksa hasil ekstraksi struk berikut. Total SUDAH dihitung kode "
    "(angka 'total_hitung_kode' vs 'total_tertera' + 'cocok' sudah "
    "diberikan) — kamu TIDAK menghitung total, JANGAN menjumlah item. "
    "Tugasmu menilai kewajaran: (1) apakah ada harga satuan yang jauh di "
    "luar kewajaran pasar warung Indonesia (mis. beras Rp 1.000.000, teh "
    "botol Rp 500.000), (2) apakah ada pola aneh (qty tidak masuk akal, "
    "item yang sama berulang, barang yang tidak mungkin ada di warung), "
    "(3) apakah kategori tiap item masuk akal. Bersikap konservatif: "
    "veto HANYA bila ada anomali konkret, bukan karena harga sedikit "
    "mahal. Bila semuanya wajar, verdict 'ok' dengan flags kosong. "
    "Jawab HANYA dengan JSON yang valid:\n"
    '{"verdict": "ok", "alasan": "semua item wajar", "flags": []}\n'
    'atau {"verdict": "veto", "alasan": "...", '
    '"flags": [{"kind": "harga_tidak_wajar", "detail": "..."}]}\n'
    "kind yang boleh dipakai: harga_tidak_wajar, item_duplikat, "
    "qty_tidak_wajar, anomali_lain. JANGAN pakai kind total_tidak_cocok "
    "(itu urusan kode, bukan kamu)."
)

# (kata kunci nama barang, harga satuan maksimum wajar dalam IDR)
PRICE_BANDS: list[tuple[tuple[str, ...], Decimal]] = [
    (("beras",), Decimal("200000")),
    (("minyak",), Decimal("100000")),
    (("gula",), Decimal("50000")),
    (("rokok", "surya", "sampoerna", "djarum", "gudang garam", "marlboro"),
     Decimal("100000")),
    (("mie", "indomie", "supermie", "sarimi"), Decimal("10000")),
    (("kopi",), Decimal("100000")),
    (("teh", "sosro"), Decimal("20000")),
    (("telur",), Decimal("100000")),
    (("gas", "lpg", "elpiji"), Decimal("50000")),
    (("plastik", "kresek"), Decimal("50000")),
    (("listrik", "token", "pln"), Decimal("1000000")),
    (("pulsa", "voucher", "kuota"), Decimal("500000")),
    (("susu",), Decimal("100000")),
    (("sabun", "sampo", "deterjen", "rinso"), Decimal("100000")),
    (("ayam", "daging", "ikan"), Decimal("200000")),
    (("galon", "air mineral", "aqua"), Decimal("100000")),
]
GENERIC_MAX_PRICE = Decimal("1000000")
MAX_QTY = Decimal("100")
LOW_CONFIDENCE = 0.4

_FENCE = re.compile(r"```(?:json)?\s*(.*?)\s*```", re.DOTALL | re.IGNORECASE)


def _normalize_name(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", name.lower()).strip()


def _price_cap(name: str) -> Decimal:
    low = name.lower()
    for keywords, cap in PRICE_BANDS:
        if any(kw in low for kw in keywords):
            return cap
    return GENERIC_MAX_PRICE


def _idr(amount: Decimal) -> str:
    """Format 'Rp 178.500' (pemisah ribuan titik, tanpa desimal bila bulat)."""
    dec = to_decimal(amount)
    if dec == dec.to_integral_value():
        return "Rp " + f"{int(dec):,}".replace(",", ".")
    return "Rp " + f"{dec:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def rule_audit(receipt: Receipt, computed_total: Decimal,
               stated_total: Decimal | None,
               reconciles: bool | None) -> list[dict]:
    """Cek aturan deterministik -> daftar flag (bisa kosong).

    Setiap flag: {"kind", "detail", "source": "rule"}. Tidak memakai
    jaringan dan tidak memakai LLM — selalu jalan.
    """
    flags: list[dict] = []

    # 1. Total tertera vs jumlah item (dihitung kode, Decimal).
    if stated_total is not None and reconciles is False:
        selisih = computed_total - to_decimal(stated_total)
        flags.append({
            "kind": "total_tidak_cocok",
            "detail": (
                f"Total tertera {_idr(stated_total)} tidak sama dengan "
                f"jumlah item {_idr(computed_total)} "
                f"(selisih {_idr(selisih)})"
            ),
            "source": "rule",
        })

    # 2. Item duplikat (nama yang sama setelah normalisasi).
    seen: dict[str, int] = {}
    for item in receipt.items:
        key = _normalize_name(item.name)
        seen[key] = seen.get(key, 0) + 1
    for name, count in seen.items():
        if count > 1:
            flags.append({
                "kind": "item_duplikat",
                "detail": f"Item '{name}' muncul {count}x di struk yang sama",
                "source": "rule",
            })

    # 3. Qty & harga per baris.
    for item in receipt.items:
        if item.qty > MAX_QTY:
            flags.append({
                "kind": "qty_tidak_wajar",
                "detail": f"Qty {item.qty} untuk '{item.name}' di luar skala warung",
                "source": "rule",
            })
        cap = _price_cap(item.name)
        if item.unit_price > cap:
            flags.append({
                "kind": "harga_tidak_wajar",
                "detail": (
                    f"Harga '{item.name}' {_idr(item.unit_price)} di atas "
                    f"ambang wajar {_idr(cap)}"
                ),
                "source": "rule",
            })

    # 4. Confidence ekstraksi rendah (termasuk tidak ada item sama sekali).
    if not receipt.items or receipt.confidence < LOW_CONFIDENCE:
        flags.append({
            "kind": "confidence_rendah",
            "detail": (
                f"Confidence ekstraksi {receipt.confidence:.2f} terlalu rendah "
                f"({len(receipt.items)} item terbaca) — perlu dicek manusia"
            ),
            "source": "rule",
        })
    return flags


def _parse_llm_json(text: str) -> dict:
    cleaned = text.strip()
    m = _FENCE.search(cleaned)
    data = json.loads(m.group(1) if m else cleaned)
    if not isinstance(data, dict):
        raise ValueError("JSON Auditor bukan objek")
    return data


class Auditor:
    """Audit hasil ekstraksi: aturan deterministik + penilaian LLM 120b."""

    model = MODEL

    def __init__(self, client: GroqClient | None = None):
        self.client = client

    def audit(self, receipt: Receipt, *,
              computed_total: Decimal | None = None,
              stated_total: Decimal | None = None,
              reconciles: bool | None = None,
              client: GroqClient | None = None) -> dict:
        """Audit satu Receipt -> audit dict.

        audit: verdict ok|veto, alasan, flags [{kind, detail, source}],
        source llm|fallback (aturan selalu jalan), model, attempts,
        delays, usage (token), error.
        """
        if computed_total is None:
            computed_total = add(it.subtotal for it in receipt.items)
        if stated_total is None:
            stated_total = receipt.stated_total
        if reconciles is None and stated_total is not None:
            reconciles = reconcile_total(
                [it.subtotal for it in receipt.items], stated_total)

        rule_flags = rule_audit(receipt, computed_total, stated_total,
                                reconciles)
        audit: dict = {
            "verdict": "veto" if rule_flags else "ok",
            "alasan": "",
            "flags": list(rule_flags),
            "source": "fallback",
            "model": self.model,
            "attempts": 0,
            "delays": [],
            "usage": None,
            "error": None,
            "computed_total": str(computed_total),
            "stated_total": str(stated_total) if stated_total is not None else None,
            "reconciles": reconciles,
        }
        if rule_flags:
            audit["alasan"] = "; ".join(f["detail"] for f in rule_flags)

        groq = client if client is not None else self.client
        if groq is None:
            groq = resolve_client(self.model)
        if groq is None:
            audit["error"] = "Groq tidak tersedia (tanpa kredensial)"
            if not audit["alasan"]:
                audit["alasan"] = "Aturan lolos; LLM tidak tersedia."
            return audit

        listing = "\n".join(
            f"- {it.name} | qty {it.qty} | @ {_idr(it.unit_price)} | "
            f"subtotal {_idr(line_total(it.qty, it.unit_price))} | "
            f"[{it.category.value}]"
            for it in receipt.items
        ) or "(tidak ada item terbaca)"
        user_prompt = (
            f"Toko: {receipt.store_name or '-'}\n"
            f"Tanggal: {receipt.date or '-'}\n"
            f"Item:\n{listing}\n"
            f"total_hitung_kode: {computed_total}\n"
            f"total_tertera: {stated_total}\n"
            f"total_cocok: {reconciles}\n"
            f"akun_kas: {receipt.cash_account.value}"
        )

        def _call():
            return groq.chat(
                [{"role": "system", "content": SYSTEM_PROMPT},
                 {"role": "user", "content": user_prompt}],
                model=self.model, max_tokens=1536, temperature=0.0,
                json_mode=True,
            )

        try:
            result, attempts, delays = call_with_retry(
                _call, max_attempts=MAX_ATTEMPTS)
        except GroqError as exc:
            audit.update({"attempts": MAX_ATTEMPTS, "error": str(exc)})
            if not audit["alasan"]:
                audit["alasan"] = "Aturan lolos; LLM gagal, fallback aturan."
            return audit
        audit.update({"attempts": attempts, "delays": delays,
                      "usage": result.get("usage") or None})
        raw = result.get("text", "")
        if not raw.strip():
            audit["error"] = "LLM mengembalikan balasan kosong"
            return audit
        try:
            data = _parse_llm_json(raw)
        except (ValueError, json.JSONDecodeError) as exc:
            audit["error"] = f"JSON Auditor tidak valid: {exc}"
            return audit

        llm_verdict = str(data.get("verdict", "ok")).strip().lower()
        llm_alasan = str(data.get("alasan", "")).strip()
        llm_flags = data.get("flags") or []
        if not isinstance(llm_flags, list):
            llm_flags = []
        seen = {(f["kind"], f["detail"]) for f in audit["flags"]}
        for entry in llm_flags:
            if not isinstance(entry, dict):
                continue
            kind = str(entry.get("kind", "anomali_lain")).strip()
            detail = str(entry.get("detail", "")).strip()
            if not detail:
                continue
            if (kind, detail) not in seen:
                audit["flags"].append(
                    {"kind": kind, "detail": detail, "source": "llm"})
                seen.add((kind, detail))
        if llm_verdict == "veto" and not audit["flags"]:
            audit["flags"].append({
                "kind": "anomali_lain",
                "detail": llm_alasan or "Auditor LLM mem-veto tanpa rincian",
                "source": "llm",
            })
        audit["source"] = "llm"
        audit["verdict"] = "veto" if audit["flags"] else "ok"
        audit["alasan"] = llm_alasan or audit["alasan"] or "Semua item wajar."
        return audit

    def run(self, receipt: Receipt, ctx: dict | None = None) -> dict:
        """Kontrak agen: Receipt + ctx -> audit dict.

        ctx boleh membawa computed_total / stated_total / reconciles /
        groq_client. Audit ditulis ke ctx["auditor"] bila ctx diberikan.
        """
        ctx = ctx or {}
        computed = ctx.get("computed_total")
        stated = ctx.get("stated_total")
        audit = self.audit(
            receipt,
            computed_total=(to_decimal(computed) if computed is not None else None),
            stated_total=(to_decimal(stated) if stated is not None else None),
            reconciles=ctx.get("reconciles"),
            client=ctx.get("groq_client"),
        )
        ctx["auditor"] = audit
        return audit
