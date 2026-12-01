# KasirLens

**Multi-agent bookkeeping copilot untuk warung & UMKM Indonesia.**

Foto struk belanja + tempelan teks chat orderan pelanggan → buku kas harian
terverifikasi. Empat agen (Extractor → Classifier → Auditor → Reporter)
bekerja berurutan di atas satu **blackboard ledger** (SQLite). Semua
penjumlahan uang dihitung kode deterministik (Python `Decimal`), **bukan**
oleh LLM — LLM hanya mengekstrak & mengklasifikasi.

Dibangun untuk **Zyrelyx Global AI Hackathon** ($15.000, sprint 1–7 Des 2026).
Lihat [ARCHITECTURE.md](ARCHITECTURE.md) untuk desain lengkap.

## Stack (gratis, $0)

| Lapisan | Pilihan |
|---|---|
| Backend | Python 3.12 + FastAPI + SQLite |
| Model | Groq free tier — `openai/gpt-oss-20b` (ekstrak/klasifikasi), `openai/gpt-oss-120b` (audit) |
| Frontend | HTML/JS statis — GitHub Pages (hari 4) |
| Deploy backend | Hugging Face Spaces (Docker SDK, CPU free) |

## Jalankan lokal

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # isi GROQ_API_KEY (free tier, https://console.groq.com)
uvicorn app.main:app --reload
# API: http://127.0.0.1:8000  |  docs: http://127.0.0.1:8000/docs
```

## Tes

```bash
pytest -q
```

## Endpoint (hari 1)

- `GET /health` — status service + DB
- `POST /api/intake` — terima teks struk/chat (upload gambar: stub, hari 2) → `job_id`
- `GET /api/jobs/{id}` — status pipeline per agen + jejak audit
- `GET /api/ledger` — entri buku kas + total (dihitung server, `Decimal`)
- `GET /api/review` — antrean transaksi yang butuh keputusan manusia

## Aturan uang

Semua nominal disimpan sebagai string `Decimal` (2 desimal, IDR). LLM
**dilarang** menghitung total — total selalu dihitung ulang oleh kode
(`app/money.py`) sebelum ditulis ke ledger. Lihat `tests/test_money.py`.

## Status

Hari 1 (1 Des): skeleton + blackboard + stub agen + CI hijau.
Rencana penuh: [PLAN.md](../PLAN.md) (di folder kerja hackathon).
