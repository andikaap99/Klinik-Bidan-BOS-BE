"""Tests isi rekam medis (kontrak 7.3, Jira 3.2.2 poin 5)."""

import uuid
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

pytestmark = pytest.mark.asyncio

TZ = ZoneInfo("Asia/Jakarta")


def _today():
    return datetime.now(TZ).date()


async def _visit_diperiksa(
    client, bidan_token, make_patient, make_visit, service_ids, slot_bersih, days=5
):
    """Booking lalu ubah status ke `diperiksa` (syarat rekam medis)."""
    d = _today() + timedelta(days=days)
    await slot_bersih(d)
    p = await make_patient()
    _, booked = await make_visit(p["id"], service_ids["USG"], d.isoformat(), sesi="sore_malam")
    bidan = {"Authorization": f"Bearer {bidan_token}"}
    res = await client.patch(
        f"/visits/{booked['id']}/status", json={"status": "diperiksa"}, headers=bidan
    )
    assert res.status_code == 200
    return d, p, booked, bidan


async def test_create_201_tampilan_bidan(
    client, bidan_token, pasien_account, make_patient, make_visit, service_ids, slot_bersih
) -> None:
    d, p, booked, bidan = await _visit_diperiksa(
        client, bidan_token, make_patient, make_visit, service_ids, slot_bersih
    )

    payload = {
        "subjective": "Mual sejak 3 hari",
        "objective": {"tekanan_darah": "110/70", "berat_badan": 58, "djj": 140},
        "assessment": "Hamil 12 minggu, emesis gravidarum",
        "plan": "Edukasi nutrisi, vitamin B6",
        "service_details": {"hpht": "2026-08-01", "usia_kehamilan_minggu": 12},
        "patient_note": "Perbanyak minum dan istirahat",
        "next_control_date": "2026-11-20",
    }
    res = await client.post(
        f"/visits/{booked['id']}/medical_record", json=payload, headers=bidan
    )
    assert res.status_code == 201, res.text
    body = res.json()
    assert set(body) == {
        "visit_id", "subjective", "objective", "assessment", "plan",
        "service_details", "patient_note", "next_control_date",
        "examined_by", "created_at",
    }
    assert body["visit_id"] == booked["id"]
    assert body["subjective"] == payload["subjective"]
    assert body["objective"] == payload["objective"]
    assert body["service_details"] == payload["service_details"]
    assert body["patient_note"] == payload["patient_note"]
    assert body["next_control_date"] == "2026-11-20"
    # examined_by = akun bidan yang login (bukan pasien)
    assert body["examined_by"] is not None
    assert body["created_at"].endswith("+07:00")

    await slot_bersih(d)


async def test_create_field_opsional_kosong(
    client, bidan_token, make_patient, make_visit, service_ids, slot_bersih
) -> None:
    """Semua field opsional: body {} tetap 201 dengan nilai default."""
    d, _, booked, bidan = await _visit_diperiksa(
        client, bidan_token, make_patient, make_visit, service_ids, slot_bersih
    )
    res = await client.post(
        f"/visits/{booked['id']}/medical_record", json={}, headers=bidan
    )
    assert res.status_code == 201, res.text
    body = res.json()
    assert body["subjective"] is None
    assert body["objective"] == {}
    assert body["service_details"] == {}
    assert body["next_control_date"] is None

    await slot_bersih(d)


async def test_create_dua_kali_409_record_exists(
    client, bidan_token, make_patient, make_visit, service_ids, slot_bersih
) -> None:
    d, _, booked, bidan = await _visit_diperiksa(
        client, bidan_token, make_patient, make_visit, service_ids, slot_bersih
    )
    payload = {"subjective": "Pertama"}
    assert (
        await client.post(
            f"/visits/{booked['id']}/medical_record", json=payload, headers=bidan
        )
    ).status_code == 201

    res = await client.post(
        f"/visits/{booked['id']}/medical_record", json={"subjective": "Kedua"}, headers=bidan
    )
    assert res.status_code == 409
    assert res.json()["code"] == "RECORD_EXISTS"

    await slot_bersih(d)


async def test_create_kunjungan_antre_409_not_examinable(
    client, bidan_token, make_patient, make_visit, service_ids, slot_bersih
) -> None:
    d = _today() + timedelta(days=5)
    await slot_bersih(d)
    p = await make_patient()
    _, booked = await make_visit(p["id"], service_ids["USG"], d.isoformat(), sesi="sore_malam")

    res = await client.post(
        f"/visits/{booked['id']}/medical_record",
        json={"subjective": "x"},
        headers={"Authorization": f"Bearer {bidan_token}"},
    )
    assert res.status_code == 409
    assert res.json()["code"] == "VISIT_NOT_EXAMINABLE"

    await slot_bersih(d)


async def test_create_kunjungan_batal_409_not_examinable(
    client, bidan_token, pasien_account, make_patient, make_visit, service_ids, slot_bersih
) -> None:
    d = _today() + timedelta(days=5)
    await slot_bersih(d)
    p = await make_patient()
    _, booked = await make_visit(p["id"], service_ids["USG"], d.isoformat(), sesi="sore_malam")
    await client.post(f"/visits/{booked['id']}/cancel", headers=pasien_account["headers"])

    res = await client.post(
        f"/visits/{booked['id']}/medical_record",
        json={"subjective": "x"},
        headers={"Authorization": f"Bearer {bidan_token}"},
    )
    assert res.status_code == 409
    assert res.json()["code"] == "VISIT_NOT_EXAMINABLE"

    await slot_bersih(d)


async def test_create_pasien_403(
    client, pasien_account, make_patient, make_visit, service_ids, slot_bersih
) -> None:
    d = _today() + timedelta(days=5)
    await slot_bersih(d)
    p = await make_patient()
    _, booked = await make_visit(p["id"], service_ids["USG"], d.isoformat(), sesi="sore_malam")

    res = await client.post(
        f"/visits/{booked['id']}/medical_record",
        json={"subjective": "x"},
        headers=pasien_account["headers"],
    )
    assert res.status_code == 403
    assert res.json()["code"] == "FORBIDDEN"

    await slot_bersih(d)


async def test_create_kunjungan_tidak_ada_404_dan_bukan_uuid_422(
    client, bidan_token
) -> None:
    bidan = {"Authorization": f"Bearer {bidan_token}"}
    res = await client.post(
        f"/visits/{uuid.uuid4()}/medical_record", json={}, headers=bidan
    )
    assert res.status_code == 404
    assert res.json()["code"] == "NOT_FOUND"

    res2 = await client.post("/visits/1/medical_record", json={}, headers=bidan)
    assert res2.status_code == 422


async def test_create_objective_bukan_objek_422(
    client, bidan_token, make_patient, make_visit, service_ids, slot_bersih
) -> None:
    """`objective`/`service_details` wajib objek JSON, bukan string/array."""
    d, _, booked, bidan = await _visit_diperiksa(
        client, bidan_token, make_patient, make_visit, service_ids, slot_bersih
    )
    for bad in ({"objective": "bukan objek"}, {"service_details": [1, 2]}):
        res = await client.post(
            f"/visits/{booked['id']}/medical_record", json=bad, headers=bidan
        )
        assert res.status_code == 422, bad
        assert res.json()["code"] == "VALIDATION_ERROR"

    await slot_bersih(d)


async def test_create_tanpa_token_401(client) -> None:
    res = await client.post(
        f"/visits/{uuid.uuid4()}/medical_record", json={"subjective": "x"}
    )
    assert res.status_code == 401


# ---------- GET /visits/{id}/medical_record (kontrak 7.2) ----------


async def _buat_record(client, bidan, visit_id, payload=None):
    payload = payload or {
        "subjective": "Mual sejak 3 hari",
        "objective": {"tekanan_darah": "110/70"},
        "assessment": "Hamil 12 minggu",
        "plan": "Edukasi nutrisi",
        "service_details": {"hpht": "2026-08-01"},
        "patient_note": "Perbanyak minum dan istirahat",
        "next_control_date": "2026-11-20",
    }
    res = await client.post(
        f"/visits/{visit_id}/medical_record", json=payload, headers=bidan
    )
    assert res.status_code == 201, res.text
    return res.json()


async def test_get_bidan_tampilan_penuh(
    client, bidan_token, make_patient, make_visit, service_ids, slot_bersih
) -> None:
    d, _, booked, bidan = await _visit_diperiksa(
        client, bidan_token, make_patient, make_visit, service_ids, slot_bersih
    )
    dibuat = await _buat_record(client, bidan, booked["id"])

    res = await client.get(f"/visits/{booked['id']}/medical_record", headers=bidan)
    assert res.status_code == 200, res.text
    body = res.json()
    assert set(body) == {
        "visit_id", "subjective", "objective", "assessment", "plan",
        "service_details", "patient_note", "next_control_date",
        "examined_by", "created_at",
    }
    assert body == dibuat

    await slot_bersih(d)


async def test_get_pasien_pemilik_hanya_tiga_field(
    client, bidan_token, pasien_account, make_patient, make_visit, service_ids, slot_bersih
) -> None:
    """Pasien hanya melihat visit_id, patient_note, next_control_date."""
    d, _, booked, bidan = await _visit_diperiksa(
        client, bidan_token, make_patient, make_visit, service_ids, slot_bersih
    )
    await _buat_record(client, bidan, booked["id"])

    res = await client.get(
        f"/visits/{booked['id']}/medical_record", headers=pasien_account["headers"]
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert set(body) == {"visit_id", "patient_note", "next_control_date"}
    assert body["patient_note"] == "Perbanyak minum dan istirahat"
    assert body["next_control_date"] == "2026-11-20"
    # Data medis internal tidak boleh bocor
    for terlarang in ("subjective", "objective", "assessment", "plan", "service_details"):
        assert terlarang not in body

    await slot_bersih(d)


async def test_get_pasien_lain_404(
    client, bidan_token, pasien_account, make_patient, make_visit, service_ids, slot_bersih
) -> None:
    d, _, booked, bidan = await _visit_diperiksa(
        client, bidan_token, make_patient, make_visit, service_ids, slot_bersih
    )
    await _buat_record(client, bidan, booked["id"])

    other = f"o_{uuid.uuid4().hex[:12]}"
    await client.post(
        "/register",
        json={"nama_lengkap": "Orang Lain", "username": other, "password": "rahasia123"},
    )
    token = (
        await client.post("/login", json={"username": other, "password": "rahasia123"})
    ).json()["access_token"]

    res = await client.get(
        f"/visits/{booked['id']}/medical_record",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert res.status_code == 404
    assert res.json()["code"] == "NOT_FOUND"

    await slot_bersih(d)


async def test_get_belum_dibuat_404(
    client, bidan_token, pasien_account, make_patient, make_visit, service_ids, slot_bersih
) -> None:
    d, _, booked, bidan = await _visit_diperiksa(
        client, bidan_token, make_patient, make_visit, service_ids, slot_bersih
    )
    res = await client.get(f"/visits/{booked['id']}/medical_record", headers=bidan)
    assert res.status_code == 404
    assert res.json()["code"] == "NOT_FOUND"
    assert res.json()["message"] == "Rekam medis tidak ditemukan"

    res_pasien = await client.get(
        f"/visits/{booked['id']}/medical_record", headers=pasien_account["headers"]
    )
    assert res_pasien.status_code == 404

    await slot_bersih(d)


async def test_get_kunjungan_tidak_ada_404_dan_bukan_uuid_422(
    client, bidan_token
) -> None:
    bidan = {"Authorization": f"Bearer {bidan_token}"}
    res = await client.get(f"/visits/{uuid.uuid4()}/medical_record", headers=bidan)
    assert res.status_code == 404

    res2 = await client.get("/visits/1/medical_record", headers=bidan)
    assert res2.status_code == 422

    res3 = await client.get(f"/visits/{uuid.uuid4()}/medical_record")
    assert res3.status_code == 401
