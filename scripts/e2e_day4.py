"""E2E Hari 4 — alur penuh browser -> backend -> ledger (lokal).

Menyalakan uvicorn (API, port 8125, DB temp) + http.server (frontend statis,
port 8130) lalu menguji lewat HTTP persis seperti yang dilakukan browser:
  1. GET /health -> ok
  2. Frontend statis: index.html / app.js / style.css / demo_results.json
     -> 200, berisi penanda yang benar
  3. POST /api/intake struk benar -> done, jejak audit 4 langkah
     (Extractor, Classifier, reconcile, Auditor), ledger terisi
  4. POST /api/intake struk total salah -> review, flag total_tidak_cocok
  5. GET /api/review -> 1 flag terbuka, computed vs stated tampil
  6. POST /api/review/{id}/resolve setuju -> ledger bertambah (hitung-ulang)
  7. POST /api/intake chat orderan -> done, pemasukan tercatat
  8. GET /api/ledger?date= -> total per tanggal benar
  9. POST /api/intake/photo -> 501 (stub, jujur: OCR belum aktif)

Pemakaian:  python scripts/e2e_day4.py
DB kerja: /tmp/kasirlens_e2e_day4.db (BUKAN kasirlens.db; tidak ikut push).
Keluar kode 1 bila langkah mana pun tidak sesuai harapan.
"""

from __future__ import annotations

import datetime
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DB_FILE = "/tmp/kasirlens_e2e_day4.db"
API_PORT = 8125
WEB_PORT = 8130
API = f"http://127.0.0.1:{API_PORT}"
WEB = f"http://127.0.0.1:{WEB_PORT}"


def http(method, url, body=None, timeout=120):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    if data:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read().decode("utf-8", errors="replace")
            try:
                return r.status, json.loads(raw)
            except json.JSONDecodeError:
                return r.status, raw
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", errors="replace")
        try:
            return e.code, json.loads(raw)
        except json.JSONDecodeError:
            return e.code, raw


def wait_up(url, proc, label, tries=40):
    for _ in range(tries):
        try:
            with urllib.request.urlopen(url, timeout=3) as r:
                if r.status == 200:
                    return True
        except Exception:
            pass
        if proc.poll() is not None:
            print(f"   !!! proses {label} mati (exit {proc.returncode})")
            return False
        time.sleep(1)
    return False


def check(name, ok, detail=""):
    print(f"   [{'OK ' if ok else 'GAGAL'}] {name}" + (f" — {detail}" if detail else ""))
    return ok


def main() -> int:
    if os.path.exists(DB_FILE):
        os.remove(DB_FILE)
    venv_py = Path("/home/hatch/workspace/zyrelyx-hackathon/.venv/bin/python")
    python = str(venv_py) if venv_py.exists() else sys.executable
    env = dict(os.environ, KASIRLENS_DB=DB_FILE, PYTHONUNBUFFERED="1")
    api_proc = subprocess.Popen(
        [python, "-m", "uvicorn", "app.main:app", "--port", str(API_PORT)],
        cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True)
    web_proc = subprocess.Popen(
        [python, "-m", "http.server", str(WEB_PORT)],
        cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    all_ok = True
    try:
        print("== 1. Server API + frontend statis naik")
        all_ok &= check("uvicorn /health", wait_up(f"{API}/health", api_proc, "uvicorn"))
        all_ok &= check("http.server index", wait_up(f"{WEB}/index.html", web_proc, "http.server", tries=10))
        if not all_ok:
            return 1

        print("== 2. GET /health")
        code, body = http("GET", f"{API}/health")
        all_ok &= check("health ok", code == 200 and body.get("status") == "ok", str(body))

        print("== 3. Frontend statis (persis yang disajikan Pages)")
        for path, needle in [
            ("index.html", "KasirLens"),
            ("app.js", "demo_results.json"),
            ("style.css", "body"),
            ("demo_results.json", "struk_warung_01"),
        ]:
            code, raw = http("GET", f"{WEB}/{path}")
            ok = code == 200 and needle in (raw if isinstance(raw, str) else json.dumps(raw))
            all_ok &= check(f"GET /{path} 200 + berisi {needle!r}", ok, f"HTTP {code}")

        print("== 4. Intake struk benar (05) -> done + ledger")
        text05 = (ROOT / "data/sample_receipts/struk_warung_05.txt").read_text()
        text05 = "\n".join(ln for ln in text05.splitlines() if not ln.startswith("DATA SINTETIS"))
        code, job = http("POST", f"{API}/api/intake", {"text": text05, "source": "text"})
        all_ok &= check("intake 202", code == 202, f"HTTP {code}")
        all_ok &= check("status done", job.get("status") == "done", job.get("status"))
        trail = job.get("audit_trail", {})
        all_ok &= check("jejak audit 4 langkah",
                         all(k in trail for k in ("extractor", "classifier", "reconcile", "auditor")),
                         f"kunci: {sorted(trail)}")
        all_ok &= check("auditor llm ok",
                         trail.get("auditor", {}).get("verdict") == "ok"
                         and trail.get("auditor", {}).get("source") == "llm",
                         str(trail.get("auditor", {}).get("verdict")))
        code, led = http("GET", f"{API}/api/ledger")
        all_ok &= check("ledger: 5 entri, keluar 132000",
                         len(led["entries"]) == 5 and led["total_pengeluaran"] == "132000.00",
                         f"{len(led['entries'])} entri, keluar {led['total_pengeluaran']}")

        print("== 5. Intake struk total salah (04) -> review")
        text04 = (ROOT / "data/sample_receipts/struk_salah_total_04.txt").read_text()
        text04 = "\n".join(ln for ln in text04.splitlines() if not ln.startswith("DATA SINTETIS"))
        code, job4 = http("POST", f"{API}/api/intake", {"text": text04, "source": "text"})
        all_ok &= check("status review", job4.get("status") == "review", job4.get("status"))
        code, rev = http("GET", f"{API}/api/review")
        all_ok &= check("antrean review: 1 flag", len(rev["open"]) == 1, f"{len(rev['open'])} flag")
        flag = rev["open"][0] if rev["open"] else {}
        all_ok &= check("flag total_tidak_cocok, 148500 vs 99999",
                         flag.get("kind") == "total_tidak_cocok"
                         and flag.get("computed_total") == "148500.00"
                         and flag.get("stated_total") == "99999.00",
                         str(flag))

        print("== 6. Resolve setuju -> ledger bertambah hitung-ulang")
        code, res = http("POST", f"{API}/api/review/{flag['flag_id']}/resolve",
                         {"decision": "setuju"})
        all_ok &= check("resolve 200", code == 200, f"HTTP {code}")
        all_ok &= check("3 entri ledger dari resolve",
                         len(res.get("ledger_entries", [])) == 3, str(res.get("ledger_entries")))
        code, led = http("GET", f"{API}/api/ledger")
        all_ok &= check("ledger: 8 entri, keluar 280500",
                         len(led["entries"]) == 8 and led["total_pengeluaran"] == "280500.00",
                         f"{len(led['entries'])} entri, keluar {led['total_pengeluaran']}")
        code, rev = http("GET", f"{API}/api/review")
        all_ok &= check("antrean review kosong", len(rev["open"]) == 0, f"{len(rev['open'])} flag")

        print("== 7. Intake chat orderan (10) -> pemasukan")
        text10 = (ROOT / "data/sample_receipts/chat_orderan_10.txt").read_text()
        text10 = "\n".join(ln for ln in text10.splitlines() if not ln.startswith("DATA SINTETIS"))
        code, job10 = http("POST", f"{API}/api/intake", {"text": text10, "source": "chat"})
        all_ok &= check("status done", job10.get("status") == "done", job10.get("status"))
        code, led = http("GET", f"{API}/api/ledger")
        all_ok &= check("ledger: 11 entri, masuk 120000, keluar 280500",
                         len(led["entries"]) == 11
                         and led["total_pemasukan"] == "120000.00"
                         and led["total_pengeluaran"] == "280500.00",
                         f"{len(led['entries'])} entri, masuk {led['total_pemasukan']}, "
                         f"keluar {led['total_pengeluaran']}")
        # Chat 10 tidak memuat tanggal di teksnya, jadi entri ledger-nya
        # bertanggal hari ini (waktu server) — jangan hardcode tanggal
        # hari skrip ini pertama ditulis.
        today = datetime.date.today().isoformat()
        code, led4 = http("GET", f"{API}/api/ledger?date={today}")
        all_ok &= check(f"ledger {today} (hari ini): 3 entri masuk 120000",
                         len(led4["entries"]) == 3 and led4["total_pemasukan"] == "120000.00",
                         f"{len(led4['entries'])} entri")

        print("== 8. Upload foto masih stub 501 (jujur)")
        # Kirim multipart sungguhan (file gambar kecil) — tanpa file,
        # FastAPI mengembalikan 422 validasi, bukan 501 dari handler.
        boundary = "----e2e4boundary"
        body8 = (f"--{boundary}\r\n"
                 'Content-Disposition: form-data; name="file"; '
                 'filename="struk.jpg"\r\n'
                 "Content-Type: image/jpeg\r\n\r\n"
                 "FAKEJPEG\r\n"
                 f"--{boundary}--\r\n").encode()
        req = urllib.request.Request(
            f"{API}/api/intake/photo", data=body8, method="POST",
            headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                code8, raw8 = r.status, r.read().decode()
        except urllib.error.HTTPError as e:
            code8, raw8 = e.code, e.read().decode()
        all_ok &= check("photo -> 501 + pesan jelas",
                         code8 == 501 and "belum aktif" in raw8,
                         f"HTTP {code8}")

        print(f"\nHASIL E2E HARI 4: {'SEMUA SESUAI HARAPAN' if all_ok else 'ADA YANG GAGAL'}")
        return 0 if all_ok else 1
    finally:
        for p in (api_proc, web_proc):
            if p.poll() is None:
                p.terminate()
                try:
                    p.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    p.kill()
        if api_proc.stdout:
            out = api_proc.stdout.read()
            if "Traceback" in out:
                print("\n--- log uvicorn (ada traceback) ---")
                print(out[-3000:])


if __name__ == "__main__":
    raise SystemExit(main())
