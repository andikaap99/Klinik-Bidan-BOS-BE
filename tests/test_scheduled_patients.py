"""Tests GET /analytics/scheduled-patients (pasien berulang)."""

import uuid
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from app.db import get_session_factory
from app.models import MedicalRecord, Visit

pytestmark = pytest.mark.asyncio

TZ = ZoneInfo("Asia/Jakarta")
AWAL_MINGGU = date(2026, 6, 15)  # Senin
_TGL_KUNJUNGAN = [
    date(2026, 5, 1),
    date(2026, 5, 10),
    date(2026, 5, 11),
    date(2026, 5, 15),
    date(2026, 5, 20),
    date(2026, 6, 1),
]


async def _tambah(
    patient_id: str,
    service_id: int,
    visit_date: date,
    next_date: date | None,
    *,
    recurring: bool = True,
    created_at: datetime | None = None,
) -> None:
    """Sisipkan kunjungan + rekam medis langsung (booking API untuk tanggal baru)."""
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
                    next_control_date=next_date,
                    is_recurring=recurring,
                    created_at=created_at or datetime(2026, 1, 1, tzinfo=TZ),
                )
            )


@pytest.fixture
async def jadwal(slot_bersih, make_patient, service_ids):
    for d in _TGL_KUNJUNGAN:
        await slot_bersih(d)

    p1 = await make_patient()
    p2 = await make_patient()
    p3 = await make_patient()
    p4 = await make_patient()
    p5 = await make_patient()

    # Dalam minggu 15-21 Juni
    await _tambah(p1["id"], service_ids["KB"], date(2026, 5, 15), date(2026, 6, 16))
    await _tambah(p2["id"], service_ids["IMUNISASI"], date(2026, 5, 20), date(2026, 6, 21))
    # Di luar minggu (Minggu sebelumnya)
    await _tambah(p3["id"], service_ids["KB"], date(2026, 5, 10), date(2026, 6, 14))
    # Bukan pasien berulang
    await _tambah(
        p4["id"], service_ids["KB"], date(2026, 5, 11), date(2026, 6, 17), recurring=False
    )
    # Rekam lama (jatuh tempo 16 Juni) sudah digantikan rekam baru (1 Agustus)
    await _tambah(
        p5["id"],
        service_ids["KB"],
        date(2026, 5, 1),
        date(2026, 6, 16),
        created_at=datetime(2026, 1, 1, tzinfo=TZ),
    )
    await _tambah(
        p5["id"],
        service_ids["KB"],
        date(2026, 6, 1),
        date(2026, 8, 1),
        created_at=datetime(2026, 6, 1, tzinfo=TZ),
    )

    yield {"p1": p1, "p2": p2, "p5": p5}
    for d in _TGL_KUNJUNGAN:
        await slot_bersih(d)


async def test_jadwal_minggu_dan_rekam_terbaru(
    client, bidan_token, jadwal
) -> None:
    # week_start bukan Senin -> dipotong ke Senin minggu itu
    res = await client.get(
        "/analytics/scheduled-patients?week_start=2026-06-17",
        headers={"Authorization": f"Bearer {bidan_token}"},
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["week_start"] == "2026-06-15"
    assert body["week_end"] == "2026-06-21"
    assert body["total"] == 2
    assert [x["patient"]["id"] for x in body["items"]] == [
        jadwal["p1"]["id"],
        jadwal["p2"]["id"],
    ]
    assert [x["next_control_date"] for x in body["items"]] == ["2026-06-16", "2026-06-21"]
    assert body["items"][0]["service"]["kode"] == "KB"
    assert body["items"][1]["service"]["kode"] == "IMUNISASI"

    hari_ini = datetime.now(TZ).date()
    assert body["items"][0]["hari_lagi"] == (date(2026, 6, 16) - hari_ini).days
    assert set(body["items"][0]) == {
        "patient", "service", "next_control_date", "hari_lagi"
    }
    assert set(body["items"][0]["patient"]) == {"id", "no_rm", "nama_lengkap"}
    assert set(body["items"][0]["service"]) == {"id", "kode", "nama"}

    # p5 tidak muncul karena rekam terbarunya jatuh tempo Agustus
    assert all(x["patient"]["id"] != jadwal["p5"]["id"] for x in body["items"])


async def test_jadwal_default_minggu_berjalan(
    client, bidan_token, make_patient, service_ids, slot_bersih
) -> None:
    hari_ini = datetime.now(TZ).date()
    kunjungan = hari_ini - timedelta(days=10)
    await slot_bersih(kunjungan)
    p = await make_patient()
    await _tambah(p["id"], service_ids["KB"], kunjungan, hari_ini)

    res = await client.get(
        "/analytics/scheduled-patients",
        headers={"Authorization": f"Bearer {bidan_token}"},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["week_start"] == (hari_ini - timedelta(days=hari_ini.weekday())).isoformat()
    ids = {x["patient"]["id"] for x in body["items"]}
    assert p["id"] in ids
    item = next(x for x in body["items"] if x["patient"]["id"] == p["id"])
    assert item["hari_lagi"] == 0

    await slot_bersih(kunjungan)


async def test_jadwal_akses_dan_validasi(
    client, pasien_account, bidan_token
) -> None:
    assert (await client.get("/analytics/scheduled-patients")).status_code == 401

    res = await client.get(
        "/analytics/scheduled-patients", headers=pasien_account["headers"]
    )
    assert res.status_code == 403
    assert res.json()["code"] == "FORBIDDEN"

    bad = await client.get(
        "/analytics/scheduled-patients?week_start=bukan-tanggal",
        headers={"Authorization": f"Bearer {bidan_token}"},
    )
    assert bad.status_code == 422
    assert bad.json()["code"] == "VALIDATION_ERROR"
