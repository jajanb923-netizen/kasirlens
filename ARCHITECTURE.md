# KasirLens — Arsitektur

> Dokumen ini menggambarkan kode **sebagaimana adanya** pada 5 Des 2026
> (Hari 5 sprint Zyrelyx, 1–7 Des 2026), termasuk bagian yang belum selesai.
> Ringkasan pemakaian ada di [README.md](README.md); demo live (mode demo,
> data sintetis): https://jajanb923-netizen.github.io/kasirlens/

## Masalah

Warung/toko kelontong UMKM Indonesia merekonsiliasi kas dengan buku tulis:
struk belanja kertas, orderan lewat chat WhatsApp, dan catatan utang
pelanggan tersebar. Aplikasi kasir menuntut input manual per transaksi —
pemilik warung tidak punya waktu untuk itu, sehingga buku kas jarang cocok
dengan uang tunai sebenarnya. Dua risiko teknis mendominasi solusi otomatis:
(1) LLM bisa salah membaca/menjumlah angka, dan kesalahan itu tidak boleh
masuk buku kas diam-diam; (2) API model gratis bisa rate-limit (HTTP 429)
tepat saat demo atau jam sibuk.

## Solusi & prinsip desain

KasirLens mengubah **teks struk belanja** dan **tempelan chat orderan**
menjadi **buku kas harian terverifikasi** dengan jejak audit per agen dan
antrean review manusia untuk kasus yang antar-agen tidak sepakat. Prinsipnya:

1. **LLM tidak pernah menghitung uang.** Model hanya mengekstrak struktur,
   mengklasifikasi, dan menilai kewajaran. Semua subtotal/total dihitung
   ulang kode deterministik (`Decimal`) dan dibandingkan dengan total yang
   tertera di struk.
2. **Veto lebih baik daripada salah catat.** Flag apa pun dari Auditor
   menahan transaksi di antrean review; ledger hanya ditulis setelah lolos
   audit atau diputuskan manusia.
3. **Degradasi, bukan kegagalan.** Setiap agen punya fallback deterministik
   berbasis aturan. Groq 429/5xx, JSON rusak, atau tidak ada kunci API tidak
   menggagalkan job — hasilnya ditandai `source: "fallback"` di jejak audit.
4. **Jujur di UI.** Status koneksi berasal dari `GET /health` sungguhan;
   mode demo diberi label hasil tersimpan; fitur yang belum ada (OCR foto,
   narasi Reporter, backend Space) dinyatakan belum ada, bukan disamarkan.
5. **Bahasa Indonesia first** — kategori, label, flag, dan pesan error dalam
   Bahasa Indonesia, sesuai pengguna warung.

## Gambaran sistem

```
┌─────────────────────────────┐        ┌──────────────────────────────────┐
│ Frontend statis             │  HTTP  │ Backend FastAPI (app/main.py)    │
│ index.html · app.js ·       │ ─────▶ │  POST /api/intake (sinkron)      │
│ style.css — GitHub Pages    │        │  GET  /api/jobs/{id}             │
│ mode LIVE / DEMO / OFFLINE  │        │  GET  /api/ledger?date=          │
└─────────────────────────────┘        │  GET  /api/review                │
        │ demo_results.json            │  POST /api/review/{id}/resolve   │
        │ (hasil tersimpan,            │  POST /api/intake/photo → 501    │
        │  tanpa panggilan API)        │  GET  /health · GET /            │
                                       └──────────────┬───────────────────┘
                                                      ▼
                                       Orchestrator (app/pipeline.py)
                                       state machine + aturan konflik
                                          │        │        │
                                    Extractor  Classifier  Auditor
                                    20b+parser 20b+kamus  aturan+120b
                                          │        │        │
                                          ▼        ▼        ▼
                                       Blackboard SQLite (app/db.py)
                                       jobs · items · ledger_entries · flags
```

Desain awal menyebut empat agen (Extractor → Classifier → Auditor →
Reporter). Yang **berjalan di pipeline** saat ini tiga agen pertama plus
langkah *reconcile* deterministik; Reporter narasi LLM belum
diimplementasikan (lihat bagian Reporter). Laporan harian dilayani
deterministik oleh `GET /api/ledger`.

## Orchestrator & state machine (`app/pipeline.py`)

`process_job(job_id)` menjalankan satu job secara **sinkron** di dalam
request `POST /api/intake` (tidak ada worker/antrean terpisah; respons 202
membawa status akhir). Transisi status tersimpan di tabel `jobs`:

```
queued → extracting → classifying → auditing → done
                                            └→ review   (veto Auditor)
        (exception tak terduga di intake → failed, error tercatat)
```

Urutan kerja persisnya:

1. Status `extracting`; Extractor menghasilkan `Receipt` (Pydantic).
2. Status `classifying`; Classifier mengembalikan kategori per indeks item;
   kategori ditempelkan ke item, lalu item ditulis ke tabel `items`.
3. **Reconcile (kode, bukan agen):** `computed_total` = jumlah subtotal item
   (`Decimal`); dibandingkan ke `stated_total` struk dengan toleransi
   Rp 0,01 (`app/money.py: reconcile_total`). Akun kas dideteksi dari teks.
   Hasilnya ditulis ke jejak audit kunci `reconcile`.
4. Status `auditing`; Auditor menerima Receipt + angka reconcile dari kode.
5. **Aturan konflik:** verdict `veto` → setiap flag ditulis ke tabel `flags`,
   status job `review`, **tidak ada entri ledger**. Verdict `ok` → satu entri
   ledger per item ditulis dari subtotal kode, status job `done`.

Jenis entri ditentukan sumber intake: `source="chat"` → `masuk`
(pemasukan dari orderan pelanggan), selain itu → `keluar` (belanja toko).
Tanggal entri = tanggal hasil ekstraksi, atau tanggal hari ini waktu server
bila struk/chat tanpa tanggal. `resolve_review()` menyelesaikan flag:
`setuju` menulis ledger dari item tersimpan (total hitung-ulang kode);
`koreksi` menerima item pengganti (item lama diganti, subtotal dihitung
ulang) atau `corrected_total` (satu entri agregat berkategori dominan);
flag ditutup `resolved` dengan teks resolusi, job menjadi `done`, dan
keputusan dicatat di jejak audit kunci `review`.

## Agen

Semua agen di `app/agents/`. Kontrak longgar `run(...)` per agen, tetapi
pipeline memakai jalur terkaya yang tersedia (mis. `classify_batch`).
Tidak ada agen yang menghitung total uang.

### 1. Extractor — `app/agents/extractor.py`

- Model **`openai/gpt-oss-20b`** via Groq, `temperature=0`, JSON mode,
  `max_tokens=2048`. Prompt (ditulis dalam sprint) memerintahkan menyalin
  total tertera apa adanya, **tidak menjumlah item**, mengisi `null` bila
  tanggal/total tidak ada, dan memperlakukan angka varian/ukuran kemasan
  ("Rokok Surya 16", "Gas LPG 3kg", "Beras 5kg") sebagai nama, bukan qty.
- Output divalidasi skema `Receipt`/`Item` (Pydantic). Item yang tidak valid
  dibuang satu per satu dan dihitung di audit (`dropped_items`); bila tidak
  ada item valid, seluruh hasil LLM ditolak.
- Fallback ke **parser aturan** (`app/parser.py`, confidence 0,45) bila:
  tidak ada kredensial Groq, Groq gagal setelah retry, balasan kosong, JSON
  tidak valid, atau skema ditolak. Parser mengenali format struk/chat
  Indonesia: `Nama 2x 38000`, `Nama Rp 28.000`, `Nama 1 kg 17500`,
  baris `TOTAL …` (termasuk klausul total di tengah baris chat), tanggal
  `02/12/2026` / `2 Des 2026` / `2026-12-02`, prefix chat `[09:02] Bu Siti:`,
  segmen chat dipisah koma, dan pengaman harga satuan < Rp 100 ditolak agar
  angka qty tidak terbaca sebagai harga. Baris tanpa harga dilewati dan
  dicatat (`lines_skipped`), tidak ditebak.

### 2. Classifier — `app/agents/classifier.py`

- Model **`openai/gpt-oss-20b`**, **satu panggilan batch** untuk semua item
  (konteks teks dibatasi 1.000 karakter), jawaban JSON
  `{"hasil": [{"index": …, "kategori": …}]}`.
- Kategori (enum `Category`): `dagangan` (stok dijual lagi), `operasional`
  (gas, plastik, token listrik, …), `utang` (bon pelanggan), `lainnya`.
- Item yang tidak dikembalikan LLM, kategorinya tidak dikenal, atau JSON
  rusak jatuh per item ke **kamus kata kunci** Bahasa Indonesia
  (`classify_rule`); jumlahnya tercatat (`rule_fallback_count`). Utang hanya
  disimpulkan dari kata konteks (bon/utang/tempo/…), bukan nama barang.
- Akun kas **bukan** tugas LLM: `detect_cash_account()` deterministik —
  `qris` bila teks menyebut QRIS/scan QR, `transfer` bila menyebut
  transfer/TF/bank/e-wallet/rekening, selain itu `tunai`.

### 3. Auditor — `app/agents/auditor.py`

Dua lapis, dan lapis pertama tidak bisa dibatalkan lapis kedua:

1. **Aturan deterministik (selalu jalan, tanpa jaringan):**
   - `total_tidak_cocok` — jumlah item (Decimal kode) ≠ total tertera;
   - `item_duplikat` — nama item ternormalisasi muncul ≥ 2×;
   - `qty_tidak_wajar` — qty > 100 (di luar skala warung);
   - `harga_tidak_wajar` — harga satuan di atas **ambang statis** per kata
     kunci barang (mis. beras > Rp 200.000, mie > Rp 10.000, teh > Rp 20.000;
     generik > Rp 1.000.000). Ambang ini sengaja longgar untuk menangkap
     kesalahan baca absurd, dan **bukan** dipelajari dari histori toko;
   - `confidence_rendah` — confidence ekstraksi < 0,4 atau 0 item terbaca.
2. **Penilaian LLM `openai/gpt-oss-120b`** atas kewajaran harga/pola/kategori.
   Prompt menegaskan total sudah dihitung kode dan LLM dilarang menjumlah;
   LLM juga dilarang memakai kind `total_tidak_cocok` (urusan kode). Flag LLM
   digabung (deduplikasi) ke flag aturan; verdict LLM `veto` tanpa flag
   dirinci menjadi flag `anomali_lain`.

Verdict akhir `veto` bila ada flag apa pun dari lapis mana pun. Bila LLM
gagal/tidak tersedia, verdict murni dari aturan (`source: "fallback"`).
Auditor tidak pernah menggagalkan pipeline sendirian.

### 4. Reporter — `app/agents/reporter.py` (belum selesai, jujur)

Modul berisi prompt narasi Bahasa Indonesia (model direncanakan
`openai/gpt-oss-20b`, hanya merangkai kata dari angka yang sudah dihitung
kode) dan `daily_totals(entries)` deterministik (pemasukan/pengeluaran/saldo
via `Decimal`). Namun `Reporter.run()` masih melempar `NotImplementedError`
dan **pipeline tidak memanggil Reporter**. Laporan harian yang benar-benar
tersedia: `GET /api/ledger` (total dihitung server) + kartu total frontend.
Mengimplementasikan narasi Reporter adalah pekerjaan lanjutan, bukan fitur
yang diklaim ada.

## Uang: `Decimal` di mana-mana (`app/money.py`)

- Semua nominal `Decimal` terkuantisasi 2 desimal (`ROUND_HALF_UP`),
  disimpan di SQLite sebagai **string** (`"178500.00"`), dan dikirim API
  sebagai string — tidak ada float uang di backend.
- `to_decimal()` mem-parse format Indonesia: `Rp 12.500` → 12500,
  `12.500,50` → 12500.50; titik dianggap pemisah ribuan hanya bila kelompok
  terakhir tepat 3 digit (sehingga `12500.50` tetap desimal).
- `line_total(qty, unit_price)`, `add(...)`, dan `reconcile_total(...)`
  adalah satu-satunya jalur penjumlahan; `Item.subtotal` adalah properti
  hitungan kode, bukan field dari LLM.
- Batas kejujuran: frontend memformat tampilan dengan `Number` JavaScript
  dan simulasi resolve mode demo berhitung lokal di browser. Angka otoritatif
  tetap string `Decimal` dari server / `demo_results.json`.

## Blackboard SQLite (`app/db.py`)

Satu file SQLite (default `./kasirlens.db`, env `KASIRLENS_DB`), empat tabel:

| Tabel | Isi |
|---|---|
| `jobs` | Satu baris per intake: `status`, `source`, `input_text`, `audit_trail` (JSON per agen), `error`, timestamp |
| `items` | Item hasil ekstraksi+klasifikasi per job: nama, qty, harga satuan, subtotal (string Decimal), kategori, confidence |
| `ledger_entries` | Buku kas final: tanggal, `kind` masuk/keluar, kategori, akun, deskripsi, nominal (string Decimal) |
| `flags` | Flag Auditor: `kind`, `detail`, `status` open/resolved, `resolution` (kolom migrasi ringan Hari 3) |

Jejak audit job adalah JSON dengan kunci `extractor`, `classifier`,
`reconcile`, `auditor`, dan `review` setelah resolusi manusia. Audit agen
mencatat `source` (`llm`/`fallback`), `model`, `attempts`, `delays`,
`usage` token, dan `error` — sehingga degradasi terlihat, bukan tersembunyi.

## Degradasi Groq: retry + fallback (`app/retry.py`, `app/groq_client.py`)

- Klien Groq memakai REST `https://api.groq.com/openai/v1/chat/completions`
  lewat `urllib` stdlib (tanpa dependensi baru), timeout 60 dtk, redirect
  ditolak. Kredensial dari env `GROQ_API_KEY`; tanpa kredensial,
  `resolve_client()` mengembalikan `None` dan semua agen langsung memakai
  fallback. `KASIRLENS_DISABLE_LLM=1` memaksa mode fallback (dipakai tes).
- `call_with_retry`: maksimal **3 percobaan**; hanya status **429 dan 5xx**
  yang di-retry (4xx lain langsung gagal ke fallback); backoff eksponensial
  `min(60, 2 × 2^attempt)` detik → jeda 2 dtk lalu 4 dtk, tidur sinkron di
  dalam request. Ini **bukan** antrean retry latar — job tidak dijadwalkan
  ulang; setelah percobaan habis, fallback aturan mengambil alih dan job
  tetap selesai (`done`/`review`) dengan sumber tercatat di audit.
- Konsekuensi latensi: intake live bisa memakan waktu beberapa detik
  (3 panggilan model berurutan, lebih lama bila retry). Frontend memberi
  timeout lebih longgar untuk intake daripada cek health.

## API (`app/main.py`, FastAPI)

| Method & path | Perilaku |
|---|---|
| `GET /` | `{service, version, docs, health}` |
| `GET /health` | Cek `SELECT 1` ke SQLite → `status: ok/degraded` |
| `POST /api/intake` | `{text, source}` → pipeline sinkron → 202 + status akhir + jejak audit. Skema menerima `date` opsional, tetapi pipeline saat ini belum memakainya (tanggal entri dari struk/hari ini). Exception pipeline → job `failed` + error, bukan 500. |
| `POST /api/intake/photo` | **Stub 501** (OCR belum aktif); multipart `file` wajib (tanpa file → 422 dari validasi FastAPI). Frontend tidak memanggil endpoint ini. |
| `GET /api/jobs/{job_id}` | Status + jejak audit; 404 bila tidak ada |
| `GET /api/ledger?date=` | Entri + total pemasukan/pengeluaran/saldo (string Decimal, server) |
| `GET /api/review` | Flag terbuka + `computed_total` vs `stated_total` dari reconcile |
| `POST /api/review/{flag_id}/resolve` | `setuju`/`koreksi` → ledger ditulis, flag resolved; 404/409/422 untuk flag tidak ada/sudah resolved/keputusan invalid |

CORS diizinkan hanya untuk origin frontend GitHub Pages proyek ini dan
`localhost`/`127.0.0.1` (port berapa pun, untuk pengembangan lokal), metode
GET/POST/OPTIONS. **Belum ada autentikasi** — instance publik hanya layak
untuk data demo; jangan taruh data kas nyata di deployment terbuka.

## Frontend (`index.html`, `app.js`, `style.css`)

Statis tanpa build step/CDN, Bahasa Indonesia, responsif. Tiga mode yang
ditentukan dari bukti, bukan tebakan:

- **LIVE** — `GET /health` (timeout 10 dtk) menjawab `status: ok`; intake,
  ledger, dan review memanggil API pada base URL terpilih (tersimpan di
  `localStorage`; preset Space yang direncanakan / lokal `127.0.0.1:8000`).
- **DEMO** — tombol **▶ Jalankan Demo** memuat `demo_results.json` (hasil
  pipeline tersimpan 4 Des 2026, Groq live, data sintetis): daftar 11 job,
  detail item + jejak audit 4 langkah (Extractor, Classifier, Reconcile,
  Auditor), ledger per tanggal, dan review Setuju/Koreksi sebagai
  **simulasi lokal** (tidak ada data dikirim/disimpan ke server).
- **OFFLINE** — health gagal; form intake nonaktif dengan penjelasan, hanya
  demo yang ditawarkan.

Upload foto hanya preview lokal (`FileReader`) dengan label jujur "OCR foto
belum aktif". Semua teks dinamis di-escape sebelum masuk DOM.

## Data demo & bukti hasil

`data/sample_receipts/`: 8 struk + 3 chat **sintetis** Bahasa Indonesia
(satu struk totalnya sengaja salah: item Rp 148.500, tertera Rp 99.999).
`scripts/gen_demo_results.py` menjalankan pipeline ke 11 sampel (DB temp)
dan menulis `demo_results.json`. Hasil tersimpan (4 Des 2026, Groq live,
27.671 token, $0): **11 job = 10 `done` + 1 `review`** (veto
`total_tidak_cocok`), extract/classify/audit semuanya `llm`, **40 entri
ledger, pemasukan Rp 574.500, pengeluaran Rp 880.500, saldo −Rp 306.000**.
Ketiga chat tanpa tanggal di teks, jadi entri-nya bertanggal 4 Des 2026
(hari generator dijalankan); rincian per tanggal ada di README.

Verifikasi kode: **pytest 91/91** (uang, parser, skema, ketiga agen dengan
LLM dimock/dimatikan, retry, pipeline, review, API) dan E2E lokal
`scripts/e2e_day4.py` (uvicorn + frontend statis: intake → done, total-salah
→ review → resolve → ledger, chat → pemasukan, ledger per tanggal, foto →
501; satu cek mengharapkan Auditor via LLM sehingga E2E penuh butuh Groq
live). CI GitHub Actions menjalankan pytest pada setiap push/PR.

## Deployment

- **Frontend: live** di GitHub Pages —
  https://jajanb923-netizen.github.io/kasirlens/ (root, `app.js`,
  `style.css`, `demo_results.json` terverifikasi HTTP 200).
- **Backend: belum ter-deploy.** `Dockerfile` siap untuk Hugging Face Spaces
  Docker SDK (Python 3.12-slim, uvicorn port 7860,
  `KASIRLENS_DB=/tmp/kasirlens.db`) dan `app.py` me-re-export aplikasi,
  tetapi Space `kunyuk95-kasirlens.hf.space` **belum ada** — pembuatan Space
  menunggu login Hugging Face pemilik akun (Kunyuk95). Frontend default
  menunjuk URL rencana itu, menampilkan kegagalan health dengan jujur, dan
  jatuh ke mode demo. `GROQ_API_KEY` nantinya diisi sebagai secret Space,
  tidak pernah di-commit (`.env` ter-gitignore; `.env.example` hanya contoh).
- Lokal: venv Python 3.12 + `pip install -r requirements.txt` +
  `GROQ_API_KEY` (opsional) + `uvicorn app.main:app --port 8000`, frontend
  via `python -m http.server 8130` — langkah persisnya di README.

## Keterbatasan yang diketahui

1. **OCR foto belum ada** — intake teks adalah jalur utama; foto hanya preview.
2. **Reporter narasi LLM belum diimplementasikan** — laporan deterministik saja.
3. **Backend belum ter-deploy** (blokir login HF pemilik) — demo publik
   memakai hasil tersimpan, bukan API live.
4. **Sinkron & satu proses** — intake menunggu 3 panggilan model (+retry);
   belum ada worker/antrean, dan SQLite satu file membatasi konkurensi tulis.
   Cukup untuk demo/satu warung, bukan multi-tenant.
5. **Tanpa autentikasi/otorisasi** dan tanpa pemisahan data per toko.
6. **Ambang harga Auditor statis** (bukan histori toko) dan kategori
   `utang` bergantung kata konteks; struk sangat tidak terstruktur bisa
   jatuh ke `confidence_rendah` → review manusia (memang disengaja).
7. Field `date` pada `POST /api/intake` diterima skema tetapi belum dipakai
   pipeline; tanggal entri berasal dari struk atau hari ini.
8. Resolve mode demo adalah simulasi browser; hanya resolve via API yang
   persisten.

## Kredit third-party

- **Groq** — API inferensi free tier; model **`openai/gpt-oss-20b`**
  (Extractor, Classifier; direncanakan juga Reporter) dan
  **`openai/gpt-oss-120b`** (Auditor).
- **FastAPI** 0.165.0 di atas **Starlette** — API, validasi request, OpenAPI,
  CORS, TestClient.
- **Pydantic** 2.14.4 — skema `Receipt`/`Item` dan kontrak API.
- **Uvicorn** 0.38.0 — server ASGI (lokal & rencana Space).
- **httpx** 0.28.1 — dependensi klien/test; **python-multipart** 0.0.20 —
  parsing multipart stub upload foto.
- **SQLite** via `sqlite3` stdlib dan **Python** 3.12 — blackboard + runtime.
- **GitHub Pages** — hosting frontend live; **GitHub Actions** — CI pytest.
- **Hugging Face Spaces** — hosting backend yang direncanakan (belum live).
- **pytest** — 91 tes.

Kode inti, prompt agen, dan data demo sintetis ditulis dalam jendela sprint
1–7 Des 2026 sesuai aturan Zyrelyx Global AI Hackathon.
