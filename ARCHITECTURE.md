# KasirLens — Arsitektur

> Dokumen awal (Hari 1, 1 Des 2026). Diperbarui seiring build.

## Masalah

Warung/toko kelontong UMKM merekonsiliasi kas dengan buku tulis: struk
kertas, orderan lewat chat WhatsApp, catatan utang pelanggan tersebar.
Aplikasi kasir menuntut input manual per transaksi — pemilik warung tidak
punya waktu untuk itu.

## Solusi

KasirLens mengubah foto struk + teks chat orderan menjadi **buku kas harian
terverifikasi**, dengan jejak audit per agen dan antrean review manusia
untuk kasus yang antar-agen tidak sepakat.

## Alur multi-agent

```
Foto struk / teks chat ──▶ ORCHESTRATOR (state machine + SQLite job ledger)
        │                       │
        │  ┌────────────────────┼────────────────────┐
        ▼  ▼                    ▼                    ▼
   EXTRACTOR              CLASSIFIER              AUDITOR               REPORTER
   (gpt-oss-20b)          (gpt-oss-20b)     (gpt-oss-120b)            (deterministik
   OCR-teks → JSON        kategori +        cek silang:               + ringkasan 20b)
   terstruktur            akun kas          total struk vs            laporan harian
   (toko, item,           (dagangan,        jumlah item;              + flag anomali
    harga, total)         operasional,     harga di luar
    + confidence)         utang)            kewajaran
                                        │
   ────────────────▶ BLACKBOARD (SQLite): jobs, items, ledger_entries, flags
                          Aturan konflik: veto auditor → antrean review manusia.
```

## Kenapa bukan wrapper generik

- **Orkestrasi nyata:** 4 agen + state machine + blackboard + resolusi konflik.
- **Validasi deterministik berlapis:** skema JSON (Pydantic), rekonsiliasi
  aritmetika oleh kode, ambang kewajaran harga dari data historis toko.
- **Degradasi anggun:** Groq 429/rate-limit → job masuk antrean retry dengan
  backoff eksponensial + parser fallback berbasis aturan; status terlihat di UI.
- **Bahasa Indonesia first:** kategori, label, dan laporan dalam Bahasa Indonesia.
- **Kebenaran angka:** semua penjumlahan uang memakai `Decimal`; LLM dilarang
  menghitung total.

## Blackboard ledger (SQLite)

| Tabel | Isi |
|---|---|
| `jobs` | satu job per intake: status pipeline, jejak audit per agen (JSON), error/retry |
| `items` | baris item hasil ekstraksi: nama, qty, harga satuan, subtotal (Decimal string) |
| `ledger_entries` | entri buku kas final: tanggal, jenis (masuk/keluar), kategori, akun kas, nominal |
| `flags` | anomali/flag auditor: jenis, detail, status (open/resolved) |

Status job: `queued → extracting → classifying → auditing → done | review`.
Veto auditor (total tidak cocok / harga di luar kewajaran) → status `review`,
masuk antrean `GET /api/review`, diselesaikan manusia via
`POST /api/review/{id}/resolve`.

## Modul agen

Semua agen di `app/agents/`, masing-masing dengan satu fungsi `run(job, ctx)`:

- `Extractor` — teks struk/chat → `Receipt` terstruktur (Pydantic) + confidence.
  Model: `openai/gpt-oss-20b`. (Hari 2)
- `Classifier` — tiap item → kategori + akun kas (dagangan / operasional /
  utang). Model: `openai/gpt-oss-20b`. (Hari 2)
- `Auditor` — cek silang: total struk vs jumlah item; harga vs ambang
  kewajaran; duplikasi. Model: `openai/gpt-oss-120b` (penalaran). (Hari 3)
- `Reporter` — deterministik: hitung total harian dari ledger (`Decimal`) +
  ringkasan Bahasa Indonesia (gpt-oss-20b, hanya merangkai kata, bukan
  menghitung). (Hari 3)

## Kontrak API

- `POST /api/intake` — terima teks (dan nanti gambar struk) → `job_id`.
- `GET /api/jobs/{id}` — status pipeline + jejak audit.
- `GET /api/ledger?date=` — entri + total pemasukan/pengeluaran hari itu.
- `GET /api/review` — antrean review manusia.
- `POST /api/review/{id}/resolve` — setujui/koreksi → ledger diperbarui.

## Deployment

- **Backend:** Hugging Face Spaces, Docker SDK, CPU free (`Dockerfile` +
  `app.py` di root repo). `GET /health` untuk keep-alive/health check.
- **Frontend:** GitHub Pages, HTML/JS statis tanpa build step (hari 4).
- **CI:** GitHub Actions, pytest di setiap push (`.github/workflows/ci.yml`).

## Kredit third-party

- Groq (model `gpt-oss-20b` / `gpt-oss-120b`, free tier)
- FastAPI, Pydantic, SQLite (Python stdlib)
- Hugging Face Spaces (hosting gratis), GitHub Pages (hosting gratis)
