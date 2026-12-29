"""Tests GET /analytics/medicines (pemakaian obat terbanyak)."""

import uuid
from datetime import date, datetime
from zoneinfo import ZoneInfo

import pytest

from app.db import get_session_factory
from app.models import MedicalRecord, Visit

pytestmark = pytest.mark.asyncio

TZ = ZoneInfo("Asia/Jakarta")
TGL = [date(2026, 6, 1), date(2026, 6, 2), date(2026, 6, 3), date(2026, 6, 4)]


async def _tambah(
    patient_id: str, service_id: int, visit_date: date, obat: list[str]
) -> None:
    async with get_session_factory()() as session:
        async with session.begin():
            visit = Visit(
                patient_id=uuid.UUID(patient_id),
                service_id=service_id,
                visit_date=visit_date,
                sesi="pagi_siang",
                queue_number=1,
                status="selesai",
            )
            session.add(visit)
            await session.flush()
            session.add(
                MedicalRecord(
                    visit_id=visit.id,
                    obat=obat,
                    created_at=datetime(2026, 1, 1, tzinfo=TZ),
                )
            )


@pytest.fixture
async def data_obat(slot_bersih, make_patient, service_ids):
    for d in TGL:
        await slot_bersih(d)
    p = await make_patient()
    await _tambah(p["id"], service_ids["BEROBAT"], TGL[0], ["Lecozine", "PP"])
    await _tambah(p["id"], service_ids["BEROBAT"], TGL[1], ["Lecozine"])
    await _tambah(
        p["id"], service_ids["BEROBAT"], TGL[2], ["PP", "lecozine", "Vitamin B6"]
    )
    await _tambah(p["id"], service_ids["BEROBAT"], TGL[3], [])
    yield
    for d in TGL:
        await slot_bersih(d)


async def test_obat_terbanyak_default_6_dan_case_insensitive(
    client, bidan_token, data_obat
) -> None:
    res = await client.get(
        "/analytics/medicines",
        headers={"Authorization": f"Bearer {bidan_token}"},
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert set(body) == {"items"}
    assert body["items"] == [
        {"nama": "Lecozine", "jumlah": 3},
        {"nama": "PP", "jumlah": 2},
        {"nama": "Vitamin B6", "jumlah": 1},
    ]
    # "lecozine" digabung ke "Lecozine" (ejaan yang paling sering muncul)
    assert len(body["items"]) == 3
    assert all(set(x) == {"nama", "jumlah"} for x in body["items"])


async def test_obat_terbanyak_limit_dan_filter_tanggal(
    client, bidan_token, data_obat
) -> None:
    bidan = {"Authorization": f"Bearer {bidan_token}"}
    res = await client.get("/analytics/medicines?limit=1", headers=bidan)
    assert res.status_code == 200
    assert len(res.json()["items"]) == 1
    assert res.json()["items"][0] == {"nama": "Lecozine", "jumlah": 3}

    # Hanya 3 Juni: di hari itu "lecozine" satu-satunya ejaan -> tampil apa adanya
    res_tgl = await client.get(
        f"/analytics/medicines?date_from={TGL[2]}&date_to={TGL[2]}", headers=bidan
    )
    assert res_tgl.json()["items"] == [
        {"nama": "lecozine", "jumlah": 1},
        {"nama": "PP", "jumlah": 1},
        {"nama": "Vitamin B6", "jumlah": 1},
    ]

    # Periode tanpa data
    res_kosong = await client.get(
        "/analytics/medicines?date_from=2020-01-01&date_to=2020-01-02", headers=bidan
    )
    assert res_kosong.json() == {"items": []}


async def test_obat_akses_dan_validasi(client, pasien_account, bidan_token) -> None:
    assert (await client.get("/analytics/medicines")).status_code == 401
    res = await client.get("/analytics/medicines", headers=pasien_account["headers"])
    assert res.status_code == 403
    assert res.json()["code"] == "FORBIDDEN"

    bidan = {"Authorization": f"Bearer {bidan_token}"}
    for query in ("limit=0", "limit=21", "date_from=bukan-tanggal"):
        bad = await client.get(f"/analytics/medicines?{query}", headers=bidan)
        assert bad.status_code == 422, query
        assert bad.json()["code"] == "VALIDATION_ERROR"
