"""Tests untuk master layanan (migrasi dfc4c98955cf) dan GET /services.

Butuh PostgreSQL dari compose berjalan dengan `alembic upgrade head`.
"""

import pytest

pytestmark = pytest.mark.asyncio

# Master sesuai Jira 2026-11-14 (Ibu Bersalin durasi 0)
SEED_COUNT = 8


async def test_services_requires_login(client) -> None:
    res = await client.get("/services")
    assert res.status_code == 401
    assert res.json()["code"] == "INVALID_CREDENTIALS"


async def test_services_pasien_shape(client, unique_username: str) -> None:
    # register + login pasien
    await client.post(
        "/register",
        json={
            "nama_lengkap": "Siti",
            "username": unique_username,
            "password": "rahasia123",
        },
    )
    token = (await client.post(
        "/login", json={"username": unique_username, "password": "rahasia123"}
    )).json()["access_token"]

    res = await client.get("/services", headers={"Authorization": f"Bearer {token}"})
    assert res.status_code == 200
    data = res.json()
    # Pagination sesuai ketentuan umum
    assert set(data) == {"items", "total", "limit", "offset"}
    assert data["total"] == SEED_COUNT
    assert data["limit"] == 20
    assert data["offset"] == 0
    # Pasien: hanya {id, kode, nama}, tanpa durasi
    for item in data["items"]:
        assert set(item) == {"id", "kode", "nama"}
    # Urutan id asc → layanan pertama sesuai urutan seed
    assert data["items"][0]["kode"] == "IBU_HAMIL"


async def test_services_bidan_dengan_durasi(client, bidan_token: str) -> None:
    res = await client.get("/services", headers={"Authorization": f"Bearer {bidan_token}"})
    assert res.status_code == 200
    items = res.json()["items"]
    for item in items:
        assert set(item) == {"id", "kode", "nama", "avg_duration_minutes"}

    by_kode = {i["kode"]: i for i in items}
    assert by_kode["IBU_HAMIL"]["avg_duration_minutes"] == 60
    assert by_kode["IMUNISASI"]["avg_duration_minutes"] == 15
    assert by_kode["KB"]["avg_duration_minutes"] == 30
    assert by_kode["PIJAT_BAYI"]["avg_duration_minutes"] == 60
    # Ibu Bersalin: durasi 0 sengaja (belum tentu)
    assert by_kode["IBU_BERSALIN"]["avg_duration_minutes"] == 0


async def test_services_pagination(client, unique_username: str) -> None:
    await client.post(
        "/register",
        json={
            "nama_lengkap": "Siti",
            "username": unique_username,
            "password": "rahasia123",
        },
    )
    token = (await client.post(
        "/login", json={"username": unique_username, "password": "rahasia123"}
    )).json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}

    page1 = await client.get("/services", params={"limit": 3, "offset": 0}, headers=headers)
    assert page1.json()["limit"] == 3
    assert len(page1.json()["items"]) == 3

    last_page = await client.get(
        "/services", params={"limit": 3, "offset": 6}, headers=headers
    )
    assert len(last_page.json()["items"]) == SEED_COUNT - 6

    empty = await client.get("/services", params={"limit": 3, "offset": 100}, headers=headers)
    assert empty.json()["items"] == []
    assert empty.json()["total"] == SEED_COUNT


@pytest.mark.parametrize("params", [{"limit": 0}, {"limit": 101}, {"offset": -1}])
async def test_services_pagination_invalid_422(
    client, unique_username: str, params: dict
) -> None:
    await client.post(
        "/register",
        json={
            "nama_lengkap": "Siti",
            "username": unique_username,
            "password": "rahasia123",
        },
    )
    token = (await client.post(
        "/login", json={"username": unique_username, "password": "rahasia123"}
    )).json()["access_token"]
    res = await client.get(
        "/services", params=params, headers={"Authorization": f"Bearer {token}"}
    )
    assert res.status_code == 422
    assert res.json()["code"] == "VALIDATION_ERROR"
