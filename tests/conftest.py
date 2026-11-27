"""Shared fixtures untuk test API (httpx + ASGI transport, tanpa server hidup)."""

import uuid
from collections.abc import AsyncIterator

import httpx
import pytest

from app.db import dispose_engine
from app.main import app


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
