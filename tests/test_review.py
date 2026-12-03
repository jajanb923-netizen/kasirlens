"""Tes antrean review Hari 3 — veto -> flag -> resolve -> ledger.

Alur: job bermasalah -> status review + flag terbuka -> manusia resolve
(setuju/koreksi) -> ledger diperbarui + flag tertutup + job done.
"""

import os
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

os.environ["KASIRLENS_DB"] = ":memory:"

from app import db  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Category, Item  # noqa: E402
from app.money import add  # noqa: E402
from app.pipeline import process_job, resolve_review  # noqa: E402

client = TestClient(app)

BAD_TOTAL = "TOKO A\nBeras 5kg 1x 55000\nTOTAL 99999"


@pytest.fixture(autouse=True)
def _fresh_db(monkeypatch, tmp_path):
    db_file = str(tmp_path / "review.db")
    monkeypatch.setenv("KASIRLENS_DB", db_file)
    monkeypatch.setenv("KASIRLENS_DISABLE_LLM", "1")
    db.init_db(db_file)
    yield db_file


_JOB_SEQ = [100]


def _bad_job(db_file):
    _JOB_SEQ[0] += 1
    job_id = f"rev{_JOB_SEQ[0]:03d}"
    with db.connect(db_file) as conn:
        db.create_job(conn, job_id, "text", BAD_TOTAL)
    summary = process_job(job_id, db_path=db_file)
    assert summary["status"] == "review"
    with db.connect(db_file) as conn:
        flags = db.list_flags_for_job(conn, job_id)
    assert len(flags) == 1
    return job_id, flags[0]["id"]


# --- level pipeline ---------------------------------------------------------

def test_resolve_setuju_tulis_ledger_hitung_ulang(_fresh_db):
    job_id, flag_id = _bad_job(_fresh_db)
    result = resolve_review(flag_id, db_path=_fresh_db, decision="setuju")
    assert result["status"] == "done"
    assert len(result["ledger_entries"]) == 1
    assert result["ledger_entries"][0]["amount"] == "55000.00"
    assert result["ledger_entries"][0]["kind"] == "keluar"
    with db.connect(_fresh_db) as conn:
        assert db.get_flag(conn, flag_id)["status"] == "resolved"
        assert db.get_job(conn, job_id)["status"] == "done"
        assert db.list_open_flags(conn) == []
        trail = db.get_job(conn, job_id)["audit_trail"]
    assert trail["review"]["decision"] == "setuju"
    assert trail["review"]["flag_kind"] == "total_tidak_cocok"


def test_resolve_koreksi_total_agregat(_fresh_db):
    job_id, flag_id = _bad_job(_fresh_db)
    result = resolve_review(flag_id, db_path=_fresh_db, decision="koreksi",
                            corrected_total=Decimal("60000"),
                            note="total struk asli 60000")
    assert result["status"] == "done"
    assert len(result["ledger_entries"]) == 1
    entry = result["ledger_entries"][0]
    assert entry["amount"] == "60000.00"
    assert "Koreksi manual" in entry["description"]
    with db.connect(_fresh_db) as conn:
        trail = db.get_job(conn, job_id)["audit_trail"]
    assert "60000" in trail["review"]["resolution"]
    assert "total struk asli 60000" in trail["review"]["resolution"]


def test_resolve_koreksi_items_ganti_dan_hitung_ulang(_fresh_db):
    job_id, flag_id = _bad_job(_fresh_db)
    items = [Item(name="Beras 5kg", qty=Decimal("1"),
                  unit_price=Decimal("55000"),
                  category=Category.DAGANGAN, confidence=1.0),
             Item(name="Minyak 1L", qty=Decimal("1"),
                  unit_price=Decimal("38000"),
                  category=Category.DAGANGAN, confidence=1.0)]
    result = resolve_review(flag_id, db_path=_fresh_db, decision="koreksi",
                            items=items)
    assert len(result["ledger_entries"]) == 2
    assert str(add(e["amount"] for e in result["ledger_entries"])) == "93000.00"
    with db.connect(_fresh_db) as conn:
        stored = db.list_items(conn, job_id)
    assert len(stored) == 2
    assert stored[1]["name"] == "Minyak 1L"


def test_resolve_koreksi_tanpa_data_ditolak(_fresh_db):
    job_id, flag_id = _bad_job(_fresh_db)
    with pytest.raises(ValueError, match="koreksi wajib"):
        resolve_review(flag_id, db_path=_fresh_db, decision="koreksi")


def test_resolve_flag_sudah_tutup_ditolak(_fresh_db):
    job_id, flag_id = _bad_job(_fresh_db)
    resolve_review(flag_id, db_path=_fresh_db, decision="setuju")
    with pytest.raises(ValueError, match="sudah resolved"):
        resolve_review(flag_id, db_path=_fresh_db, decision="setuju")


def test_resolve_flag_tidak_ada(_fresh_db):
    with pytest.raises(LookupError):
        resolve_review(99999, db_path=_fresh_db, decision="setuju")


def test_resolve_decision_tidak_valid(_fresh_db):
    job_id, flag_id = _bad_job(_fresh_db)
    with pytest.raises(ValueError, match="decision harus"):
        resolve_review(flag_id, db_path=_fresh_db, decision="abaikan")


# --- level API --------------------------------------------------------------

def test_api_review_end_to_end(_fresh_db):
    created = client.post("/api/intake", json={"text": BAD_TOTAL,
                                               "source": "text"}).json()
    assert created["status"] == "review"

    review = client.get("/api/review").json()
    assert len(review["open"]) == 1
    flag = review["open"][0]
    assert flag["kind"] == "total_tidak_cocok"
    assert flag["computed_total"] == "55000.00"
    assert flag["stated_total"] == "99999.00"
    assert "Rp 99.999" in flag["detail"]

    # Ledger masih kosong sebelum resolve.
    assert client.get("/api/ledger").json()["entries"] == []

    r = client.post(f"/api/review/{flag['flag_id']}/resolve",
                    json={"decision": "setuju"})
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "done"
    assert body["decision"] == "setuju"
    assert len(body["ledger_entries"]) == 1
    assert body["ledger_entries"][0]["amount"] == "55000.00"

    # Antrean kosong lagi; ledger terisi; job done.
    assert client.get("/api/review").json()["open"] == []
    ledger = client.get("/api/ledger").json()
    assert ledger["total_pengeluaran"] == "55000.00"
    assert client.get(f"/api/jobs/{created['job_id']}").json()["status"] == "done"

    # Resolve kedua kali -> 409; flag tak dikenal -> 404.
    r2 = client.post(f"/api/review/{flag['flag_id']}/resolve",
                     json={"decision": "setuju"})
    assert r2.status_code == 409
    assert client.post("/api/review/99999/resolve",
                       json={"decision": "setuju"}).status_code == 404


def test_api_resolve_koreksi_total(_fresh_db):
    created = client.post("/api/intake", json={"text": BAD_TOTAL,
                                               "source": "text"}).json()
    flag = client.get("/api/review").json()["open"][0]
    r = client.post(f"/api/review/{flag['flag_id']}/resolve",
                    json={"decision": "koreksi", "corrected_total": "60000"})
    assert r.status_code == 200
    assert r.json()["ledger_entries"][0]["amount"] == "60000.00"
    assert client.get("/api/ledger").json()["total_pengeluaran"] == "60000.00"


def test_api_resolve_koreksi_tanpa_data_422(_fresh_db):
    client.post("/api/intake", json={"text": BAD_TOTAL, "source": "text"})
    flag = client.get("/api/review").json()["open"][0]
    r = client.post(f"/api/review/{flag['flag_id']}/resolve",
                    json={"decision": "koreksi"})
    assert r.status_code == 422


def test_api_resolve_chat_jadi_pemasukan(_fresh_db):
    """Orderan chat yang di-veto lalu di-setujui -> ledger 'masuk'."""
    chat = ("[09:02] Bu Siti: Beras 5kg 1x 55000, Minyak 2x 38000. "
            "Total 99999 ya Bu")
    created = client.post("/api/intake", json={"text": chat,
                                               "source": "chat"}).json()
    assert created["status"] == "review"
    flag = client.get("/api/review").json()["open"][0]
    r = client.post(f"/api/review/{flag['flag_id']}/resolve",
                    json={"decision": "setuju"})
    assert r.status_code == 200
    assert r.json()["ledger_entries"][0]["kind"] == "masuk"
    ledger = client.get("/api/ledger").json()
    assert ledger["total_pemasukan"] == "131000.00"
    assert ledger["saldo"] == "131000.00"
