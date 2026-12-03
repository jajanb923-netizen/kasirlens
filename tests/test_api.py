"""Tes API — endpoint Hari 1 (health, intake, jobs, ledger, review)."""

import os

import pytest
from fastapi.testclient import TestClient

os.environ["KASIRLENS_DB"] = ":memory:"

from app import db  # noqa: E402
from app.main import app  # noqa: E402

client = TestClient(app)


@pytest.fixture(autouse=True)
def _fresh_db(monkeypatch, tmp_path):
    """Tiap tes pakai DB file sementara yang bersih."""
    db_file = str(tmp_path / "test.db")
    monkeypatch.setenv("KASIRLENS_DB", db_file)
    # Matikan LLM: intake menjalankan pipeline fallback (tanpa jaringan).
    monkeypatch.setenv("KASIRLENS_DISABLE_LLM", "1")
    db.init_db(db_file)
    yield


def test_health_ok():
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"


def test_root():
    r = client.get("/")
    assert r.status_code == 200
    assert r.json()["service"] == "kasirlens"


def test_intake_membuat_job_dan_menjalankan_pipeline():
    r = client.post("/api/intake", json={
        "text": "WARUNG BERKAH\nBeras 5kg 1x 55000\nMinyak 1L 2x 38000\nTOTAL 131000",
        "source": "text",
    })
    assert r.status_code == 202
    body = r.json()
    assert body["job_id"]
    # Pipeline Hari 3 jalan sinkron: ekstrak+klasifikasi+audit selesai
    # (fallback aturan di tes); lolos audit -> status done, masuk ledger.
    assert body["status"] == "done"
    assert "extractor" in body["audit_trail"]
    assert "classifier" in body["audit_trail"]
    assert "auditor" in body["audit_trail"]
    assert body["audit_trail"]["extractor"]["source"] == "fallback"
    assert body["audit_trail"]["reconcile"]["match"] is True
    assert body["audit_trail"]["auditor"]["verdict"] == "ok"
    ledger = client.get("/api/ledger").json()
    assert len(ledger["entries"]) == 2
    assert ledger["total_pengeluaran"] == "131000.00"
    assert ledger["total_pemasukan"] == "0.00"


def test_intake_teks_kosong_ditolak():
    r = client.post("/api/intake", json={"text": "", "source": "text"})
    assert r.status_code == 422


def test_get_job_dan_404():
    created = client.post("/api/intake", json={"text": "struk contoh", "source": "text"}).json()
    r = client.get(f"/api/jobs/{created['job_id']}")
    assert r.status_code == 200
    # "struk contoh" tanpa item terbaca -> confidence 0 -> veto auditor.
    assert r.json()["status"] == "review"
    assert r.json()["audit_trail"]["auditor"]["verdict"] == "veto"
    assert client.get("/api/jobs/tidakada").status_code == 404


def test_ledger_kosong_total_nol():
    r = client.get("/api/ledger")
    assert r.status_code == 200
    assert r.json()["entries"] == []
    assert r.json()["total_pemasukan"] == "0.00"
    assert r.json()["total_pengeluaran"] == "0.00"


def test_review_kosong():
    r = client.get("/api/review")
    assert r.status_code == 200
    assert r.json()["open"] == []


def test_upload_foto_stub_501():
    r = client.post("/api/intake/photo",
                    files={"file": ("struk.jpg", b"fake-bytes", "image/jpeg")})
    assert r.status_code == 501
