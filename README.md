# KasirLens

> **English summary** — KasirLens is a multi-agent bookkeeping copilot for
> Indonesian micro-shops (*warung* / UMKM). Paste receipt text or a customer
> chat order and a pipeline of agents — Extractor → Classifier → Auditor,
> coordinated by an orchestrator over a shared SQLite "blackboard" ledger —
> turns it into a verified daily cash book. All money arithmetic is done by
> deterministic Python `Decimal` code, never by the LLM: models only extract,
> classify, and judge plausibility. When Groq rate-limits (HTTP 429), each
> agent retries with exponential backoff and then degrades to a rule-based
> fallback instead of failing the job. Anything the Auditor vetoes is held in
> a human review queue and never touches the ledger until a person decides.
> **Live demo (stored results, synthetic data):**
> https://jajanb923-netizen.github.io/kasirlens/ — click **▶ Jalankan Demo**.
> The backend is not deployed yet (see "Status deployment" below); the demo
> page honestly falls back to saved pipeline output. Photo OCR and the
> LLM-narrated Reporter are **not** implemented in this sprint — details and
> limitations are stated plainly below. Full design: [ARCHITECTURE.md](ARCHITECTURE.md).

**Multi-agent bookkeeping copilot untuk warung & UMKM Indonesia.**
Dibangun untuk **Zyrelyx Global AI Hackathon** (sprint 1–7 Des 2026, target
submit Devpost 6 Des 2026). Biaya build & demo: **$0** (Groq free tier +
GitHub Pages; backend direncanakan di Hugging Face Spaces free CPU).

## Masalah

Jutaan warung/toko kelontong UMKM Indonesia masih merekonsiliasi kas dengan
buku tulis: struk belanja kertas, orderan masuk lewat chat WhatsApp, dan
catatan utang pelanggan tersebar di tempat berbeda. Aplikasi kasir yang ada
menuntut input manual per transaksi — pemilik warung tidak punya waktu untuk
itu, jadi buku kas sering tidak pernah cocok dengan uang di laci.

## Solusi

KasirLens mengubah **teks struk belanja** dan **tempelan chat orderan
pelanggan** menjadi **buku kas harian terverifikasi**, otomatis, dengan jejak
audit per agen:

1. Pemilik warung menempel teks struk / chat orderan di frontend.
2. Pipeline agen bekerja berurutan di atas satu **blackboard ledger** SQLite:
   **Extractor** mengekstrak item terstruktur, **Classifier** memberi kategori,
   kode menghitung ulang total dengan `Decimal` (*reconcile*), lalu
   **Auditor** memeriksa kewajaran dan boleh mem-**veto**.
3. Lolos audit → entri masuk buku kas. Di-veto → masuk **antrean review**
   manusia dan **tidak** masuk ledger sebelum diputuskan.
4. Laporan harian (pemasukan, pengeluaran, saldo) dihitung deterministik oleh
   server dari ledger (`GET /api/ledger`) dan ditampilkan frontend.

Aturan uang yang tidak bisa ditawar: **LLM dilarang menghitung total.**
Extractor hanya menyalin total yang tertera di struk; semua subtotal dan total
dihitung ulang kode (`app/money.py`, `Decimal` 2 desimal, format Indonesia
`Rp 12.500` / `12.500,50` dikenali) sebelum apa pun ditulis ke ledger.

## Cara kerja pipeline

```
teks struk / chat
   │
   ▼
ORCHESTRATOR (app/pipeline.py — state machine sinkron di atas SQLite)
   queued → extracting → classifying → auditing → done | review | failed
   │
   ├─ 1. EXTRACTOR   Groq openai/gpt-oss-20b → Receipt (Pydantic)
   │                 gagal/429 persisten → parser fallback berbasis aturan
   ├─ 2. CLASSIFIER  Groq openai/gpt-oss-20b (batch) → kategori per item
   │                 (dagangan / operasional / utang / lainnya)
   │                 item yang tidak terjawab → kamus kata kunci aturan
   ├─    RECONCILE   kode Decimal: jumlah item vs total tertera (toleransi Rp 0,01)
   ├─ 3. AUDITOR     aturan deterministik + Groq openai/gpt-oss-120b
   │                 flag apa pun = veto → antrean review, bukan ledger
   ▼
BLACKBOARD SQLite: jobs · items · ledger_entries · flags
   │
   └─ LAPORAN        GET /api/ledger — total harian Decimal dari server
                     (Reporter narasi LLM: BELUM diimplementasikan, lihat bawah)
```

Setiap langkah menulis **jejak audit** ke job (`extractor`, `classifier`,
`reconcile`, `auditor`, dan `review` bila diresolusi manusia): sumber hasil
(`llm` atau `fallback`), model, jumlah percobaan, delay retry, pemakaian
token, dan error bila ada. Frontend menampilkan jejak ini apa adanya.

**Degradasi saat Groq 429/5xx:** setiap panggilan agen di-retry maksimal
3 percobaan dengan backoff eksponensial (2 dtk, 4 dtk; cap 60 dtk —
`app/retry.py`), lalu jatuh ke fallback deterministik: parser aturan untuk
Extractor, kamus kata kunci untuk Classifier, aturan murni untuk Auditor.
Tanpa `GROQ_API_KEY` pun pipeline tetap jalan penuh dalam mode fallback.
Tidak ada antrean worker terpisah: intake diproses **sinkron** di dalam
request HTTP, dan status akhir (`done`/`review`) langsung dikembalikan.

**Jenis & tanggal entri:** `source="chat"` (orderan pelanggan) = pemasukan
(`masuk`); sumber lain (struk belanja) = pengeluaran (`keluar`). Tanggal entri
= tanggal di struk, atau tanggal hari ini (waktu server) bila struk tanpa
tanggal. Akun kas (`tunai`/`transfer`/`qris`) dideteksi deterministik dari
kata kunci teks, bukan oleh LLM.

## Demo live (GitHub Pages)

**https://jajanb923-netizen.github.io/kasirlens/**

Frontend statis (`index.html` + `app.js` + `style.css`, tanpa build step,
tanpa CDN). Karena backend belum ter-deploy (lihat bawah), halaman membuka
dalam keadaan "API tidak terjangkau — mode demo" dan tombol
**▶ Jalankan Demo** menampilkan hasil pipeline tersimpan dari
`demo_results.json`: 11 job contoh yang bisa diklik (item + jejak audit per
agen), buku kas harian, dan antrean review dengan tombol Setuju/Koreksi
(simulasi lokal di browser — tidak tersimpan ke server). Status koneksi
selalu berasal dari `GET /health` sungguhan, tidak pernah ditebak; base URL
API bisa diganti (preset Space / lokal) dan tersimpan di `localStorage`.

### Data demo & hasil terverifikasi

Semua data demo **sintetis** (bukan transaksi nyata): 8 struk warung +
3 chat orderan Bahasa Indonesia di `data/sample_receipts/`, termasuk satu
struk yang totalnya sengaja salah untuk menunjukkan veto Auditor.

Hasil tersimpan di `demo_results.json` dihasilkan 4 Des 2026 dari pipeline
**Groq live** (27.671 token, $0):

| Hasil | Nilai |
|---|---|
| Job contoh | 11 — **10 `done`** + **1 `review`** (veto `total_tidak_cocok`: jumlah item Rp 148.500 vs total tertera Rp 99.999) |
| Sumber hasil | extract + classify + audit semuanya `llm` di 11 job |
| Entri ledger | 40 |
| Pemasukan | Rp 574.500 |
| Pengeluaran | Rp 880.500 |
| Saldo | −Rp 306.000 |

Rincian per tanggal: 2 Des pengeluaran Rp 238.500 (9 entri); 3 Des
pengeluaran Rp 132.000 (5 entri — struk total-salah tertahan di review, belum
masuk ledger); 4 Des pemasukan Rp 574.500 / pengeluaran Rp 510.000
(26 entri). Ketiga chat orderan tidak memuat tanggal di teksnya, jadi entri
ledger-nya bertanggal hari pipeline demo dijalankan (4 Des 2026).

## Status deployment — jujur

| Bagian | Status |
|---|---|
| Frontend GitHub Pages | **Live** — https://jajanb923-netizen.github.io/kasirlens/ |
| Mode demo (hasil tersimpan) | **Live** di halaman Pages di atas |
| Backend Hugging Face Space | **Belum ter-deploy.** `Dockerfile` (Docker SDK, port 7860) sudah siap dan frontend default menunjuk `https://kunyuk95-kasirlens.hf.space`, tetapi Space itu **belum ada** — pembuatannya menunggu login Hugging Face dari pemilik akun (Kunyuk95). Sampai Space hidup, gunakan Mode Demo atau jalankan API lokal. |
| Upload foto struk / OCR | **Belum aktif.** `POST /api/intake/photo` adalah stub yang mengembalikan **501** dengan pesan jelas; frontend hanya menampilkan preview foto. Jalur utama sprint ini adalah intake **teks**. |
| Reporter (narasi LLM) | **Belum diimplementasikan.** `app/agents/reporter.py` berisi prompt + `daily_totals()` deterministik, tetapi `run()` masih melempar `NotImplementedError` dan pipeline tidak memanggilnya. Laporan harian saat ini deterministik via `GET /api/ledger` + kartu total di frontend. |

## Jalankan lokal

Butuh Python 3.12. Kunci Groq bersifat opsional (tanpa kunci, pipeline jalan
dengan fallback aturan); kunci gratis dari https://console.groq.com.

```bash
git clone https://github.com/jajanb923-netizen/kasirlens.git
cd kasirlens
python3.12 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

# Opsi A — kunci lewat environment:
export GROQ_API_KEY=<kunci-groq-anda>
uvicorn app.main:app --host 127.0.0.1 --port 8000

# Opsi B — kunci lewat file .env (uvicorn yang memuatnya; aplikasi
# sendiri hanya membaca environment variable):
cp .env.example .env   # isi GROQ_API_KEY di .env, JANGAN commit file ini
uvicorn app.main:app --host 127.0.0.1 --port 8000 --env-file .env
```

API di http://127.0.0.1:8000 — dokumentasi interaktif (OpenAPI) di
http://127.0.0.1:8000/docs, health check di `/health`. Database SQLite
default `./kasirlens.db` (ubah lewat env `KASIRLENS_DB`); env
`KASIRLENS_DISABLE_LLM=1` mematikan LLM secara eksplisit (mode fallback
murni, dipakai tes).

Frontend lokal (terminal kedua, dari folder repo):

```bash
python -m http.server 8130
# buka http://127.0.0.1:8130/ lalu klik preset "Lokal (http://127.0.0.1:8000)"
```

Contoh intake via curl:

```bash
curl -X POST http://127.0.0.1:8000/api/intake \
  -H 'Content-Type: application/json' \
  -d '{"source":"text","text":"WARUNG BERKAH JAYA\n02/12/2026\nBeras 5kg 1x 55000\nMinyak Goreng 1L 2x 38000\nTOTAL 131000"}'
curl 'http://127.0.0.1:8000/api/ledger?date=2026-12-02'
```

## Endpoint API

| Method & path | Keterangan |
|---|---|
| `GET /` | Info service + tautan docs/health |
| `GET /health` | `{status, db, service, version}` — cek DB `SELECT 1` |
| `POST /api/intake` | Body JSON `{text, source}` (`source`: `text`/`chat`; skema juga menerima `date` tetapi pipeline saat ini belum memakainya). Menjalankan pipeline sinkron, mengembalikan **202** + `{job_id, status, source, audit_trail, error}` dengan status akhir `done`/`review`/`failed`. |
| `POST /api/intake/photo` | **Stub 501** — upload foto/OCR belum aktif (multipart `file` wajib ada; tanpa file FastAPI mengembalikan 422 validasi). Pakai intake teks. |
| `GET /api/jobs/{job_id}` | Status pipeline + jejak audit satu job; 404 bila tidak ada |
| `GET /api/ledger?date=YYYY-MM-DD` | Entri buku kas (semua tanggal bila `date` kosong) + `total_pemasukan`, `total_pengeluaran`, `saldo` — string `Decimal` 2 desimal, dihitung server |
| `GET /api/review` | `{open: [...]}` flag veto yang menunggu manusia, masing-masing dengan `computed_total` (hitung-ulang kode) vs `stated_total` (tertera di struk) |
| `POST /api/review/{flag_id}/resolve` | Body `{decision: "setuju"\|"koreksi", corrected_total?, items?, note?}`. `setuju` = pakai total hitung-ulang kode; `koreksi` wajib menyertakan `items` pengganti **atau** `corrected_total`. Menulis ledger, menutup flag, job jadi `done`. Error: 404 flag tidak ada, 409 flag sudah diresolusi, 422 keputusan tidak valid. |

Catatan: API belum memiliki autentikasi — jangan ekspos instance berisi data
nyata ke publik apa adanya.

## Tes & verifikasi

```bash
pip install pytest        # pytest tidak ada di requirements.txt runtime
pytest -q                 # 91 passed (terverifikasi 5 Des 2026)
python scripts/e2e_day4.py  # E2E lokal: uvicorn + frontend statis, alur penuh
```

- **pytest 91/91 hijau** — uang `Decimal`, parser fallback, skema Pydantic,
  Extractor/Classifier/Auditor (LLM dimock/dimatikan, deterministik),
  retry/backoff, pipeline, review queue, dan API. CI GitHub Actions
  menjalankan `pytest -q` di setiap push/PR (`.github/workflows/ci.yml`).
- **E2E Hari 4** (`scripts/e2e_day4.py`) menyalakan uvicorn (port 8125, DB
  temp `/tmp`) + `http.server` (port 8130) lalu menguji alur browser→API:
  health, file frontend 200, intake struk benar → `done`, struk total-salah
  → `review` + flag, resolve `setuju` → ledger bertambah dari hitung-ulang,
  chat orderan → pemasukan, ledger per tanggal, dan foto → 501. Satu ceknya
  mengharapkan Auditor berjalan via LLM, jadi E2E penuh butuh Groq live;
  tanpa Groq pipeline tetap selesai lewat fallback (cek itu yang akan gagal,
  bukan pipeline-nya).
- Skrip pendukung lain: `scripts/gen_demo_results.py` (menghasilkan
  `demo_results.json` dari 11 sampel), `scripts/e2e_day2.py`,
  `scripts/e2e_day3.py`.

## Struktur repo

```
index.html · app.js · style.css   frontend statis GitHub Pages (tanpa build)
demo_results.json                 hasil pipeline tersimpan untuk Mode Demo
app/main.py                       FastAPI: endpoint + CORS untuk Pages/lokal
app/pipeline.py                   orchestrator state machine + resolusi review
app/agents/extractor.py           Extractor (gpt-oss-20b + parser fallback)
app/agents/classifier.py          Classifier (gpt-oss-20b batch + kata kunci)
app/agents/auditor.py             Auditor (aturan Decimal + gpt-oss-120b)
app/agents/reporter.py            Reporter — prompt + daily_totals; narasi LLM belum jalan
app/parser.py                     parser fallback aturan (struk/chat Indonesia)
app/money.py                      SEMUA aritmetika uang (Decimal)
app/models.py                     skema Pydantic antar-agen & API
app/db.py                         blackboard SQLite (jobs/items/ledger/flags)
app/groq_client.py                klien Groq REST (urllib stdlib)
app/retry.py                      retry backoff eksponensial (429/5xx)
data/sample_receipts/             8 struk + 3 chat SINTETIS
scripts/                          generator demo + runner E2E
tests/                            pytest (91 tes)
Dockerfile · app.py               deployment Hugging Face Spaces (direncanakan)
```

## Kredit third-party

- **Groq** — API inferensi free tier; model **`openai/gpt-oss-20b`**
  (Extractor, Classifier) dan **`openai/gpt-oss-120b`** (Auditor).
- **FastAPI** 0.165.0 (di atas **Starlette**) — framework API + OpenAPI.
- **Pydantic** 2.14.4 — validasi skema antar-agen dan API.
- **Uvicorn** 0.38.0 — server ASGI.
- **httpx** 0.28.1 — dependensi klien/test (termasuk Starlette TestClient).
- **python-multipart** 0.0.20 — parsing multipart untuk stub upload foto.
- **SQLite** (Python stdlib `sqlite3`) — blackboard ledger; **Python** 3.12.
- **GitHub Pages** — hosting frontend live; **GitHub Actions** — CI pytest.
- **Hugging Face Spaces** — hosting backend yang **direncanakan**
  (`Dockerfile` siap; Space belum ter-deploy, menunggu login pemilik).
- **pytest** — test suite.

Semua kode inti, prompt agen, dan data demo sintetis ditulis dalam jendela
sprint 1–7 Des 2026 sesuai aturan hackathon. Lihat
[ARCHITECTURE.md](ARCHITECTURE.md) untuk desain, keputusan, dan keterbatasan.
