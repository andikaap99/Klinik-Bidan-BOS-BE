"""Shared fixtures untuk test API (httpx + ASGI transport, tanpa server hidup).

Isolasi database
----------------
Test **tidak boleh** menyentuh DB dev. Sebelum `app.main` di-import, konfigurasi
diarahkan ke DB khusus test:

- `TEST_DATABASE_URL` bila diisi di `.env` / environment.
- Kalau tidak, diturunkan dari `DATABASE_URL` dengan menambah akhiran `_test`
  (mis. `dss_klinik` -> `dss_klinik_test`).

DB test dibuat otomatis bila belum ada, lalu dimigrasi `alembic upgrade head`.
Guard terakhir: nama DB **wajib** berakhiran `_test`, kalau tidak test berhenti
sebelum menyentuh apa pun.

Prasyarat: container database hidup (`docker compose up -d db`).
"""

import os
import subprocess
import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[1]


def _test_database_url() -> str:
    """URL DB test: dari TEST_DATABASE_URL, atau turunan DATABASE_URL + `_test`."""
    explicit = os.environ.get("TEST_DATABASE_URL", "").strip()
    if explicit:
        return explicit

    base = os.environ.get("DATABASE_URL", "").strip()
    if not base:
        # Baca .env sederhana agar tidak bergantung pada pydantic-settings di sini
        for line in (ROOT / ".env").read_text().splitlines():
            if line.startswith("DATABASE_URL="):
                base = line.split("=", 1)[1].strip()
                break
    if not base:
        raise RuntimeError(
            "DATABASE_URL tidak ditemukan; set TEST_DATABASE_URL atau DATABASE_URL di .env"
        )

    parts = urlsplit(base)
    nama = parts.path.lstrip("/")
    if nama.endswith("_test"):
        return base
    return urlunsplit(parts._replace(path=f"/{nama}_test"))


TEST_DATABASE_URL = _test_database_url()
TEST_DB_NAME = urlsplit(TEST_DATABASE_URL).path.lstrip("/")

# Guard: jangan pernah menjalankan test terhadap DB non-test.
if not TEST_DB_NAME.endswith("_test"):
    raise RuntimeError(
        f"DB test harus berakhiran '_test', dapat '{TEST_DB_NAME}'. "
        "Periksa TEST_DATABASE_URL / DATABASE_URL."
    )

# Arahkan aplikasi ke DB test SEBELUM app.main (dan settings) di-import.
os.environ["DATABASE_URL"] = TEST_DATABASE_URL

from app.db import dispose_engine  # noqa: E402
from app.main import app  # noqa: E402


def _sync_url(url: str) -> str:
    """URL untuk psycopg/Alembic (sync driver)."""
    return url.replace("postgresql+asyncpg://", "postgresql://")


def _ensure_database() -> None:
    """Buat DB test bila belum ada (konek ke DB maintenance `postgres`)."""
    import psycopg

    parts = urlsplit(_sync_url(TEST_DATABASE_URL))
    admin = urlunsplit(parts._replace(path="/postgres"))
    with psycopg.connect(admin, autocommit=True) as conn:
        ada = conn.execute(
            "SELECT 1 FROM pg_database WHERE datname = %s", (TEST_DB_NAME,)
        ).fetchone()
        if not ada:
            conn.execute(f'CREATE DATABASE "{TEST_DB_NAME}"')


def _migrate() -> None:
    """Terapkan seluruh migrasi (sekaligus seed layanan) ke DB test."""
    subprocess.run(
        ["uv", "run", "alembic", "upgrade", "head"],
        cwd=ROOT,
        env={**os.environ, "DATABASE_URL": TEST_DATABASE_URL},
        check=True,
        capture_output=True,
        text=True,
    )


def _reset_data() -> None:
    """Kosongkan data transaksi agar tiap sesi test reproducible."""
    import psycopg

    with psycopg.connect(_sync_url(TEST_DATABASE_URL), autocommit=True) as conn:
        conn.execute(
            "TRUNCATE visits, queue_counters, patients, medical_records, "
            "forecasts, clinic_closures RESTART IDENTITY CASCADE"
        )
        conn.execute(
            "DELETE FROM users WHERE username <> %s",
            (os.environ.get("SEED_BIDAN_USERNAME", "bidan1"),),
        )
        conn.execute("ALTER SEQUENCE patient_rm_seq RESTART WITH 1")


@pytest.fixture(scope="session", autouse=True)
def database_test_siap() -> None:
    """Sekali per sesi: pastikan DB test ada, termigrasi, dan bersih."""
    _ensure_database()
    _migrate()
    _reset_data()


@pytest.fixture(autouse=True)
async def fresh_engine() -> AsyncIterator[None]:
    """Engine global dibuat per satu event loop; pytest-asyncio membuat loop baru
    per test. Buang engine tiap test agar pool tidak terikat ke loop yang salah."""
    await dispose_engine()
    yield
    await dispose_engine()


@pytest.fixture
async def bidan_token(client) -> str:
    """Buat akun bidan sementara (password diketahui test), bersihkan setelahnya.

    Tidak bergantung pada akun seed bidan1 karena password aslinya bisa berubah.
    """
    from sqlalchemy import func, select

    from app.core.security import hash_password
    from app.db import get_session_factory
    from app.models import User

    username = f"b_{uuid.uuid4().hex[:10]}"
    factory = get_session_factory()
    async with factory() as session:
        async with session.begin():
            session.add(
                User(
                    username=username,
                    password_hash=hash_password("testpass123"),
                    role="bidan",
                    nama_lengkap="Bidan Test",
                )
            )
    res = await client.post("/login", json={"username": username, "password": "testpass123"})
    assert res.status_code == 200, "Akun bidan test gagal login"
    try:
        yield res.json()["access_token"]
    finally:
        async with factory() as session:
            async with session.begin():
                user = await session.scalar(
                    select(User).where(func.lower(User.username) == username.lower())
                )
                if user is not None:
                    await session.delete(user)


@pytest.fixture
async def client() -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test/api/v1") as c:
        yield c


@pytest.fixture
def unique_username() -> str:
    """Username unik per test agar tidak berbenturan antar test dan run berulang."""
    return f"t_{uuid.uuid4().hex[:12]}"


@pytest.fixture
async def pasien_account(client, unique_username: str) -> dict:
    """Akun pasien terdaftar & ter-login: {username, password, headers}."""
    await client.post(
        "/register",
        json={
            "nama_lengkap": "Siti Aminah",
            "username": unique_username,
            "password": "rahasia123",
        },
    )
    res = await client.post(
        "/login", json={"username": unique_username, "password": "rahasia123"}
    )
    assert res.status_code == 200, "Akun pasien test gagal login"
    token = res.json()["access_token"]
    return {
        "username": unique_username,
        "password": "rahasia123",
        "headers": {"Authorization": f"Bearer {token}"},
    }


@pytest.fixture
def make_patient(client, pasien_account: dict):
    """Factory: buat profil pasien via API, kembalikan dict data lengkap.

    Nama default dibuat unik per pemanggilan karena backend dengan benar
    menolak duplikat (nama + tanggal lahir + penanggung jawab) lintas akun
    maupun antar test/run.
    """

    async def _create(**overrides) -> dict:
        body = {
            "nama_lengkap": f"Dewi {uuid.uuid4().hex[:8]}",
            "tanggal_lahir": "1995-04-12",
            "jenis_kelamin": "P",
            "nama_penanggung_jawab": "Budi Santoso",
        }
        body.update(overrides)
        res = await client.post("/patients", json=body, headers=pasien_account["headers"])
        assert res.status_code == 201, f"Buat profil gagal: {res.text}"
        return res.json()

    return _create


# ---------- Fixture area kunjungan (dipakai lintas file test) ----------

from datetime import date  # noqa: E402

from sqlalchemy import delete, select  # noqa: E402

from app.core.config import get_settings  # noqa: E402
from app.db import get_session_factory  # noqa: E402
from app.models import (  # noqa: E402
    ClinicClosure,
    MedicalRecord,
    QueueCounter,
    Visit,
)


@pytest.fixture
def set_kuota(monkeypatch):
    """Nyalakan kuota dengan panjang sesi & toleransi tertentu (menit)."""

    def _set(pagi: int = 0, sore: int = 0, toleransi: int = 0) -> None:
        base = get_settings()
        monkeypatch.setattr(
            "app.services.visit_service.get_settings",
            lambda: base.model_copy(
                update={
                    "session_pagi_siang_minutes": pagi,
                    "session_sore_malam_minutes": sore,
                    "session_overflow_tolerance_minutes": toleransi,
                }
            ),
        )

    return _set


@pytest.fixture
async def slot_bersih():
    """Bersihkan kunjungan/counter/closure pada satu tanggal (isolasi test).

    Rekam medis dihapus lebih dulu karena FK `ON DELETE RESTRICT` ke `visits`.
    """

    async def _clean(d: date) -> None:
        async with get_session_factory()() as session:
            async with session.begin():
                visit_ids = select(Visit.id).where(Visit.visit_date == d)
                await session.execute(
                    delete(MedicalRecord).where(MedicalRecord.visit_id.in_(visit_ids))
                )
                await session.execute(delete(Visit).where(Visit.visit_date == d))
                await session.execute(
                    delete(QueueCounter).where(QueueCounter.visit_date == d)
                )
                await session.execute(
                    delete(ClinicClosure).where(ClinicClosure.tanggal == d)
                )

    return _clean


@pytest.fixture
async def add_closure():
    """Sisipkan baris hari tutup: sesi None = seharian, selain itu sesi tertentu."""

    async def _add(d: date, sesi: str | None = None, alasan: str | None = None) -> None:
        async with get_session_factory()() as session:
            async with session.begin():
                session.add(ClinicClosure(tanggal=d, sesi=sesi, alasan=alasan))

    return _add


@pytest.fixture
def make_visit(client, pasien_account, make_patient):
    """Factory booking: kembalikan (status_code, json)."""

    async def _book(
        patient_id: str, service_id: int, visit_date: str, sesi: str = "pagi_siang", **kw
    ):
        res = await client.post(
            "/visits",
            json={
                "patient_id": patient_id,
                "service_id": service_id,
                "visit_date": visit_date,
                "sesi": sesi,
                **kw,
            },
            headers=pasien_account["headers"],
        )
        return res.status_code, res.json()

    return _book


@pytest.fixture
async def service_ids(client, pasien_account) -> dict:
    res = await client.get("/services", headers=pasien_account["headers"])
    return {item["kode"]: item["id"] for item in res.json()["items"]}
