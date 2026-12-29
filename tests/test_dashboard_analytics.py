"""Tests GET /analytics/summary, /trend, /breakdown (kontrak 8.2–8.4)."""

import uuid
from datetime import date

import pytest

from app.db import get_session_factory
from app.models import Visit

pytestmark = pytest.mark.asyncio

# Senin 2025-02-03 s/d Minggu 2025-02-16 (jauh dari tanggal test lain)
SEN = date(2025, 2, 3)
RAB = date(2025, 2, 5)
JUM = date(2025, 2, 7)


async def _tambah(
    patient_id: str,
    service_id: int,
    visit_date: date,
    queue_number: int,
    sesi: str = "pagi_siang",
    status: str = "selesai",
) -> None:
    async with get_session_factory()() as session:
        async with session.begin():
            session.add(
                Visit(
                    patient_id=uuid.UUID(patient_id),
                    service_id=service_id,
                    visit_date=visit_date,
                    sesi=sesi,
                    queue_number=queue_number,
                    status=status,
                )
            )


@pytest.fixture
async def data_kunjungan(slot_bersih, make_patient, service_ids):
    for d in (SEN, RAB, JUM):
        await slot_bersih(d)
    p1 = await make_patient()
    p2 = await make_patient()
    p3 = await make_patient()  # hanya kunjungan batal

    await _tambah(p1["id"], service_ids["BEROBAT"], SEN, 1)
    await _tambah(p2["id"], service_ids["KB"], SEN, 2)
    await _tambah(p3["id"], service_ids["USG"], SEN, 3, status="batal")
    await _tambah(p2["id"], service_ids["IMUNISASI"], RAB, 1)
    await _tambah(p1["id"], service_ids["BEROBAT"], RAB, 1, sesi="sore_malam")
    await _tambah(p1["id"], service_ids["KB"], JUM, 1)

    yield {"p1": p1, "p2": p2, "p3": p3}

    for d in (SEN, RAB, JUM):
        await slot_bersih(d)


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


async def test_summary_angka_periode(client, bidan_token, data_kunjungan) -> None:
    res = await client.get(
        f"/analytics/summary?date_from={SEN}&date_to={JUM}",
        headers=_auth(bidan_token),
    )
    assert res.status_code == 200, res.text
    assert res.json() == {
        "periode": {"dari": str(SEN), "sampai": str(JUM)},
        "total_kunjungan": 6,
        "selesai": 5,
        "batal": 1,
        "pasien_unik": 3,
        "pasien_baru": 2,  # p3 hanya punya kunjungan batal
        "rata_kunjungan_per_hari": 1.2,
    }


async def test_trend_harian_zero_fill_dan_filter(
    client, bidan_token, data_kunjungan, service_ids
) -> None:
    res = await client.get(
        f"/analytics/trend?date_from={SEN}&date_to={JUM}",
        headers=_auth(bidan_token),
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["interval"] == "day"
    assert [p["total"] for p in body["points"]] == [2, 0, 2, 0, 1]
    assert body["points"][0]["tanggal"] == str(SEN)

    res = await client.get(
        f"/analytics/trend?date_from={SEN}&date_to={JUM}"
        f"&service_id={service_ids['BEROBAT']}",
        headers=_auth(bidan_token),
    )
    assert [p["total"] for p in res.json()["points"]] == [1, 0, 1, 0, 0]

    res = await client.get(
        f"/analytics/trend?date_from={SEN}&date_to={JUM}&sesi=sore_malam",
        headers=_auth(bidan_token),
    )
    assert [p["total"] for p in res.json()["points"]] == [0, 0, 1, 0, 0]

    # service_id tak dikenal -> semua nol, bukan error
    res = await client.get(
        f"/analytics/trend?date_from={SEN}&date_to={JUM}&service_id=32767",
        headers=_auth(bidan_token),
    )
    assert res.status_code == 200
    assert [p["total"] for p in res.json()["points"]] == [0, 0, 0, 0, 0]


async def test_trend_bucket_minggu_dan_bulan(client, bidan_token, data_kunjungan) -> None:
    res = await client.get(
        f"/analytics/trend?date_from={SEN}&date_to=2025-02-16&interval=week",
        headers=_auth(bidan_token),
    )
    assert res.status_code == 200, res.text
    assert res.json()["points"] == [
        {"tanggal": "2025-02-03", "total": 5},
        {"tanggal": "2025-02-10", "total": 0},
    ]

    res = await client.get(
        f"/analytics/trend?date_from={SEN}&date_to=2025-04-15&interval=month",
        headers=_auth(bidan_token),
    )
    assert res.json()["points"] == [
        {"tanggal": "2025-02-01", "total": 5},
        {"tanggal": "2025-03-01", "total": 0},
        {"tanggal": "2025-04-01", "total": 0},
    ]


async def test_breakdown_layanan_sesi_hari(
    client, bidan_token, data_kunjungan, service_ids
) -> None:
    res = await client.get(
        f"/analytics/breakdown?date_from={SEN}&date_to={JUM}",
        headers=_auth(bidan_token),
    )
    assert res.status_code == 200, res.text
    body = res.json()

    # batal tidak dihitung -> USG tidak muncul
    assert {x["service_id"]: x["total"] for x in body["per_layanan"]} == {
        service_ids["BEROBAT"]: 2,
        service_ids["KB"]: 2,
        service_ids["IMUNISASI"]: 1,
    }
    assert body["per_sesi"] == [
        {"sesi": "pagi_siang", "total": 4},
        {"sesi": "sore_malam", "total": 1},
    ]
    assert body["per_hari_minggu"] == [
        {"hari": "senin", "total": 2},
        {"hari": "selasa", "total": 0},
        {"hari": "rabu", "total": 2},
        {"hari": "kamis", "total": 0},
        {"hari": "jumat", "total": 1},
        {"hari": "sabtu", "total": 0},
        {"hari": "minggu", "total": 0},
    ]


async def test_summary_tanpa_parameter_30_hari_terakhir(
    client, bidan_token, data_kunjungan
) -> None:
    res = await client.get("/analytics/summary", headers=_auth(bidan_token))
    assert res.status_code == 200, res.text
    periode = res.json()["periode"]
    dari = date.fromisoformat(periode["dari"])
    sampai = date.fromisoformat(periode["sampai"])
    assert (sampai - dari).days == 29


@pytest.mark.parametrize(
    "path",
    ["/analytics/summary", "/analytics/trend", "/analytics/breakdown"],
)
async def test_rentang_terbalik_422(client, bidan_token, path) -> None:
    res = await client.get(
        f"{path}?date_from={JUM}&date_to={SEN}", headers=_auth(bidan_token)
    )
    assert res.status_code == 422
    assert res.json()["code"] == "VALIDATION_ERROR"


async def test_interval_tidak_dikenal_422(client, bidan_token) -> None:
    res = await client.get(
        "/analytics/trend?interval=year", headers=_auth(bidan_token)
    )
    assert res.status_code == 422
    assert res.json()["code"] == "VALIDATION_ERROR"


@pytest.mark.parametrize(
    "path", ["/analytics/summary", "/analytics/trend", "/analytics/breakdown"]
)
async def test_hanya_bidan(client, pasien_account, path) -> None:
    res = await client.get(path, headers=pasien_account["headers"])
    assert res.status_code == 403
    assert res.json()["code"] == "FORBIDDEN"
