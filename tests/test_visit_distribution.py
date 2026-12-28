"""Tests GET /patient-visit-distribution."""

import uuid
from datetime import date, datetime
from zoneinfo import ZoneInfo

import pytest

from app.db import get_session_factory
from app.models import Visit

pytestmark = pytest.mark.asyncio

D_JAN = date(2025, 1, 6)  # Senin
D_FEB = date(2025, 2, 3)  # Senin
LIBUR_PENUH = date(2025, 1, 13)  # Senin, tutup seharian
LIBUR_SESI = date(2025, 3, 3)  # Senin, tutup sesi pagi saja


async def _tambah_kunjungan(patient_id: str, service_id: int, tanggal: date) -> None:
    async with get_session_factory()() as session:
        async with session.begin():
            session.add(
                Visit(
                    patient_id=uuid.UUID(patient_id),
                    service_id=service_id,
                    visit_date=tanggal,
                    sesi="pagi_siang",
                    queue_number=1,
                    status="selesai",
                )
            )


@pytest.fixture
async def data_2025(client, make_patient, service_ids, add_closure, slot_bersih):
    for d in (D_JAN, D_FEB, LIBUR_PENUH, LIBUR_SESI):
        await slot_bersih(d)
    p = await make_patient()
    await _tambah_kunjungan(p["id"], service_ids["IBU_HAMIL"], D_JAN)
    await _tambah_kunjungan(p["id"], service_ids["KB"], D_FEB)
    await add_closure(LIBUR_PENUH, alasan="Libur nasional")
    await add_closure(LIBUR_SESI, sesi="pagi_siang", alasan="Bidan absen pagi")
    yield
    for d in (D_JAN, D_FEB, LIBUR_PENUH, LIBUR_SESI):
        await slot_bersih(d)


async def test_sebaran_tahun_lampau_stddev(
    client, bidan_token, data_2025
) -> None:
    res = await client.get(
        "/patient-visit-distribution?year=2025",
        headers={"Authorization": f"Bearer {bidan_token}"},
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["year"] == 2025
    assert body["timezone"] == "Asia/Jakarta"

    monthly = body["monthly"]
    assert len(monthly) == 12
    assert [m["label"] for m in monthly] == [
        "Jan", "Feb", "Mar", "Apr", "Mei", "Jun",
        "Jul", "Agu", "Sep", "Okt", "Nov", "Des",
    ]
    assert [m["visits"] for m in monthly] == [1, 1, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0]
    # Band dari 12 nilai bulanan: mean 2/12, std populasi
    assert all(m["normal_min"] == 0.0 for m in monthly)
    assert all(m["normal_max"] == 0.54 for m in monthly)

    harian = body["daily_poisson"]
    assert set(harian) == {"average_per_day", "unit", "by_weekday", "poisson_pmf"}
    assert harian["unit"] == "pasien/hari"
    # 2 kunjungan / 364 hari berjalan (365 hari 2025 - 1 hari tutup seharian;
    # tutup sesi pagi tidak mengurangi)
    assert harian["average_per_day"] == 0.01

    per_hari = {x["weekday"]: x for x in harian["by_weekday"]}
    assert [x["weekday"] for x in harian["by_weekday"]] == [1, 2, 3, 4, 5, 6, 7]
    assert per_hari[1]["label"] == "Sen" and per_hari[1]["label_en"] == "Mon"
    assert per_hari[2]["label_en"] == "Tue"
    # 2 kunjungan Senin / (52 Senin - 1 hari tutup) = 0.04
    assert per_hari[1]["average_visits"] == 0.04
    assert all(per_hari[d]["average_visits"] == 0.0 for d in range(2, 8))

    pmf = harian["poisson_pmf"]
    assert pmf[0]["k"] == 0
    assert pmf[0]["probability"] == 0.99005
    assert pmf[1]["probability"] == 0.0099
    assert len(pmf) == 11


@pytest.mark.parametrize(
    ("metode", "bawah", "atas"),
    [("iqr", 0.0, 0.0), ("poisson", 0.0, 0.97)],
)
async def test_metode_band_lain(
    client, bidan_token, data_2025, metode, bawah, atas
) -> None:
    res = await client.get(
        f"/patient-visit-distribution?year=2025&normal_band_method={metode}",
        headers={"Authorization": f"Bearer {bidan_token}"},
    )
    assert res.status_code == 200, res.text
    monthly = res.json()["monthly"]
    assert all(m["normal_min"] == bawah for m in monthly)
    assert all(m["normal_max"] == atas for m in monthly)


async def test_tahun_kosong_dan_default_tahun_berjalan(
    client, bidan_token
) -> None:
    bidan = {"Authorization": f"Bearer {bidan_token}"}

    kosong = await client.get(
        "/patient-visit-distribution?year=2024", headers=bidan
    )
    assert kosong.status_code == 200
    body = kosong.json()
    assert body["year"] == 2024
    assert body["monthly"] and all(m["visits"] == 0 for m in body["monthly"])
    assert all(m["normal_min"] == 0.0 and m["normal_max"] == 0.0 for m in body["monthly"])
    harian = body["daily_poisson"]
    assert harian["average_per_day"] == 0.0
    assert all(x["average_visits"] == 0.0 for x in harian["by_weekday"])
    assert harian["poisson_pmf"][0] == {"k": 0, "probability": 1.0}
    assert harian["poisson_pmf"][1] == {"k": 1, "probability": 0.0}

    sekarang = await client.get("/patient-visit-distribution", headers=bidan)
    assert sekarang.status_code == 200
    assert sekarang.json()["year"] == datetime.now(ZoneInfo("Asia/Jakarta")).year
    assert len(sekarang.json()["monthly"]) == 12


async def test_akses_dan_validasi(client, pasien_account, bidan_token) -> None:
    assert (await client.get("/patient-visit-distribution")).status_code == 401

    res = await client.get(
        "/patient-visit-distribution", headers=pasien_account["headers"]
    )
    assert res.status_code == 403
    assert res.json()["code"] == "FORBIDDEN"

    bidan = {"Authorization": f"Bearer {bidan_token}"}
    for query in (
        "year=1999",
        "year=2101",
        "timezone=Mars/Base",
        "normal_band_method=median",
    ):
        salah = await client.get(f"/patient-visit-distribution?{query}", headers=bidan)
        assert salah.status_code == 422, query
        assert salah.json()["code"] == "VALIDATION_ERROR"
