"""Tests daftar kunjungan (kontrak 6.2, Jira 3.2.2)."""

import uuid
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

pytestmark = pytest.mark.asyncio

TZ = ZoneInfo("Asia/Jakarta")


def _today():
    return datetime.now(TZ).date()


async def test_list_pasien_hanya_miliknya(
    client, pasien_account, make_patient, make_visit, service_ids, slot_bersih
) -> None:
    d1 = _today() + timedelta(days=5)
    d2 = _today() + timedelta(days=6)
    await slot_bersih(d1)
    await slot_bersih(d2)

    p1 = await make_patient()
    await make_visit(p1["id"], service_ids["USG"], d1.isoformat(), sesi="sore_malam")
    await make_visit(p1["id"], service_ids["KB"], d2.isoformat(), sesi="sore_malam")

    res = await client.get("/visits", headers=pasien_account["headers"])
    assert res.status_code == 200, res.text
    body = res.json()
    assert set(body) == {"items", "total", "limit", "offset"}
    assert body["total"] == 2
    assert body["limit"] == 20 and body["offset"] == 0

    item = body["items"][0]
    assert set(item) == {
        "id", "patient", "service", "visit_date", "sesi", "queue_number", "status"
    }
    assert set(item["patient"]) == {"id", "no_rm", "nama_lengkap"}
    assert set(item["service"]) == {"id", "nama"}
    assert item["patient"]["id"] == p1["id"]
    # Urut tanggal terbaru dulu
    assert [i["visit_date"] for i in body["items"]] == [d2.isoformat(), d1.isoformat()]

    await slot_bersih(d1)
    await slot_bersih(d2)


async def test_list_isolasi_antar_akun(
    client, pasien_account, make_patient, make_visit, service_ids, slot_bersih
) -> None:
    """Akun lain tidak melihat kunjungan akun ini."""
    d = _today() + timedelta(days=5)
    await slot_bersih(d)
    p = await make_patient()
    await make_visit(p["id"], service_ids["USG"], d.isoformat(), sesi="sore_malam")

    other = f"o_{uuid.uuid4().hex[:12]}"
    await client.post(
        "/register",
        json={"nama_lengkap": "Orang Lain", "username": other, "password": "rahasia123"},
    )
    token = (
        await client.post("/login", json={"username": other, "password": "rahasia123"})
    ).json()["access_token"]
    res = await client.get("/visits", headers={"Authorization": f"Bearer {token}"})
    assert res.status_code == 200
    assert res.json()["total"] == 0

    await slot_bersih(d)


async def test_list_patient_id_milik_orang_lain_404(
    client, pasien_account, make_patient, make_visit, service_ids, slot_bersih
) -> None:
    """Filter patient_id milik akun lain: 404, bukan list kosong (kontrak §1)."""
    d = _today() + timedelta(days=5)
    await slot_bersih(d)
    p = await make_patient()
    await make_visit(p["id"], service_ids["USG"], d.isoformat(), sesi="sore_malam")

    other = f"o_{uuid.uuid4().hex[:12]}"
    await client.post(
        "/register",
        json={"nama_lengkap": "Orang Lain", "username": other, "password": "rahasia123"},
    )
    token = (
        await client.post("/login", json={"username": other, "password": "rahasia123"})
    ).json()["access_token"]

    res = await client.get(
        f"/visits?patient_id={p['id']}", headers={"Authorization": f"Bearer {token}"}
    )
    assert res.status_code == 404
    assert res.json()["code"] == "NOT_FOUND"

    await slot_bersih(d)


async def test_list_filter_status_dan_tanggal(
    client, pasien_account, make_patient, make_visit, service_ids, slot_bersih
) -> None:
    d1 = _today() + timedelta(days=4)
    d2 = _today() + timedelta(days=5)
    await slot_bersih(d1)
    await slot_bersih(d2)

    p = await make_patient()
    _, b1 = await make_visit(p["id"], service_ids["USG"], d1.isoformat(), sesi="sore_malam")
    await make_visit(p["id"], service_ids["KB"], d2.isoformat(), sesi="sore_malam")
    # Batalkan satu agar status berbeda
    await client.post(f"/visits/{b1['id']}/cancel", headers=pasien_account["headers"])

    headers = pasien_account["headers"]

    res = await client.get("/visits?status=antre", headers=headers)
    assert res.json()["total"] == 1
    assert res.json()["items"][0]["status"] == "antre"

    res = await client.get("/visits?status=batal", headers=headers)
    assert res.json()["total"] == 1

    res = await client.get(f"/visits?visit_date={d1.isoformat()}", headers=headers)
    assert res.json()["total"] == 1
    assert res.json()["items"][0]["visit_date"] == d1.isoformat()

    res = await client.get(
        f"/visits?date_from={d1.isoformat()}&date_to={d2.isoformat()}", headers=headers
    )
    assert res.json()["total"] == 2

    res = await client.get(f"/visits?date_from={d2.isoformat()}", headers=headers)
    assert res.json()["total"] == 1

    await slot_bersih(d1)
    await slot_bersih(d2)


async def test_list_pagination(
    client, pasien_account, make_patient, make_visit, service_ids, slot_bersih
) -> None:
    d = _today() + timedelta(days=6)
    await slot_bersih(d)
    p = await make_patient()
    for kode in ("USG", "KB", "IMUNISASI"):
        await make_visit(p["id"], service_ids[kode], d.isoformat(), sesi="sore_malam")

    headers = pasien_account["headers"]
    hal1 = await client.get("/visits?limit=2&offset=0", headers=headers)
    hal2 = await client.get("/visits?limit=2&offset=2", headers=headers)
    assert hal1.json()["total"] == 3
    assert len(hal1.json()["items"]) == 2
    assert len(hal2.json()["items"]) == 1
    assert hal1.json()["limit"] == 2

    # limit di luar batas -> 422
    bad = await client.get("/visits?limit=101", headers=headers)
    assert bad.status_code == 422
    assert bad.json()["code"] == "VALIDATION_ERROR"

    await slot_bersih(d)


async def test_list_bidan_melihat_semua(
    client, bidan_token, pasien_account, make_patient, make_visit, service_ids, slot_bersih
) -> None:
    d = _today() + timedelta(days=6)
    await slot_bersih(d)
    p = await make_patient()
    await make_visit(p["id"], service_ids["USG"], d.isoformat(), sesi="sore_malam")

    res = await client.get("/visits", headers={"Authorization": f"Bearer {bidan_token}"})
    assert res.status_code == 200
    assert res.json()["total"] >= 1
    assert any(i["patient"]["id"] == p["id"] for i in res.json()["items"])

    # Bidan boleh filter patient_id siapa pun
    res2 = await client.get(
        f"/visits?patient_id={p['id']}",
        headers={"Authorization": f"Bearer {bidan_token}"},
    )
    assert res2.status_code == 200
    assert res2.json()["total"] == 1

    await slot_bersih(d)


async def test_list_tanpa_token_401(client) -> None:
    res = await client.get("/visits")
    assert res.status_code == 401
    assert res.json()["code"] == "INVALID_CREDENTIALS"


async def test_list_param_tidak_valid_422(client, pasien_account) -> None:
    headers = pasien_account["headers"]
    for q in (
        "status=ngawur",
        "patient_id=bukan-uuid",
        "visit_date=2026-13-45",
        "date_from=kemarin",
        "offset=-1",
    ):
        res = await client.get(f"/visits?{q}", headers=headers)
        assert res.status_code == 422, q
        assert res.json()["code"] == "VALIDATION_ERROR"


# ---------- GET /visits/{id} (kontrak 6.3) ----------


async def test_detail_owner_200_bentuk_kontrak(
    client, pasien_account, make_patient, make_visit, service_ids, slot_bersih
) -> None:
    d = _today() + timedelta(days=5)
    await slot_bersih(d)
    p = await make_patient()
    _, booked = await make_visit(
        p["id"], service_ids["USG"], d.isoformat(), sesi="sore_malam", keluhan="Nyeri perut"
    )

    res = await client.get(f"/visits/{booked['id']}", headers=pasien_account["headers"])
    assert res.status_code == 200, res.text
    body = res.json()
    assert set(body) == {
        "id", "patient", "service", "visit_date", "sesi", "queue_number",
        "status", "keluhan", "registered_at", "started_at", "finished_at",
    }
    assert body["id"] == booked["id"]
    assert body["patient"]["no_rm"] == p["no_rm"]
    assert body["service"]["id"] == service_ids["USG"]
    assert set(body["service"]) == {"id", "nama"}
    assert body["keluhan"] == "Nyeri perut"
    assert body["status"] == "antre"
    assert body["registered_at"].endswith("+07:00")
    assert body["started_at"] is None
    assert body["finished_at"] is None

    await slot_bersih(d)


async def test_detail_bidan_200(
    client, bidan_token, pasien_account, make_patient, make_visit, service_ids, slot_bersih
) -> None:
    d = _today() + timedelta(days=5)
    await slot_bersih(d)
    p = await make_patient()
    _, booked = await make_visit(p["id"], service_ids["KB"], d.isoformat(), sesi="sore_malam")

    res = await client.get(
        f"/visits/{booked['id']}", headers={"Authorization": f"Bearer {bidan_token}"}
    )
    assert res.status_code == 200
    assert res.json()["id"] == booked["id"]

    await slot_bersih(d)


async def test_detail_milik_orang_lain_404(
    client, pasien_account, make_patient, make_visit, service_ids, slot_bersih
) -> None:
    d = _today() + timedelta(days=5)
    await slot_bersih(d)
    p = await make_patient()
    _, booked = await make_visit(p["id"], service_ids["USG"], d.isoformat(), sesi="sore_malam")

    other = f"o_{uuid.uuid4().hex[:12]}"
    await client.post(
        "/register",
        json={"nama_lengkap": "Orang Lain", "username": other, "password": "rahasia123"},
    )
    token = (
        await client.post("/login", json={"username": other, "password": "rahasia123"})
    ).json()["access_token"]

    res = await client.get(
        f"/visits/{booked['id']}", headers={"Authorization": f"Bearer {token}"}
    )
    assert res.status_code == 404
    assert res.json()["code"] == "NOT_FOUND"
    # Pesan sama dengan "tidak ada", tidak membocorkan kepemilikan
    res2 = await client.get(
        f"/visits/{uuid.uuid4()}", headers={"Authorization": f"Bearer {token}"}
    )
    assert res2.status_code == 404
    assert res2.json()["message"] == res.json()["message"]

    await slot_bersih(d)


async def test_detail_id_bukan_uuid_422_dan_tanpa_token_401(
    client, pasien_account
) -> None:
    res = await client.get("/visits/1", headers=pasien_account["headers"])
    assert res.status_code == 422
    assert res.json()["code"] == "VALIDATION_ERROR"

    res2 = await client.get(f"/visits/{uuid.uuid4()}")
    assert res2.status_code == 401


async def test_detail_status_batal_tetap_bisa_dilihat(
    client, pasien_account, make_patient, make_visit, service_ids, slot_bersih
) -> None:
    """Berbeda dari /estimation: detail kunjungan batal tetap 200."""
    d = _today() + timedelta(days=5)
    await slot_bersih(d)
    p = await make_patient()
    _, booked = await make_visit(p["id"], service_ids["USG"], d.isoformat(), sesi="sore_malam")
    await client.post(f"/visits/{booked['id']}/cancel", headers=pasien_account["headers"])

    res = await client.get(f"/visits/{booked['id']}", headers=pasien_account["headers"])
    assert res.status_code == 200
    assert res.json()["status"] == "batal"

    await slot_bersih(d)


# ---------- PATCH /visits/{id}/status (kontrak 6.6) ----------


async def _book(client, pasien_account, make_patient, make_visit, service_ids, slot_bersih, days=5):
    d = _today() + timedelta(days=days)
    await slot_bersih(d)
    p = await make_patient()
    _, booked = await make_visit(p["id"], service_ids["USG"], d.isoformat(), sesi="sore_malam")
    return d, p, booked


async def test_status_antre_ke_diperiksa_isi_started_at(
    client, bidan_token, pasien_account, make_patient, make_visit, service_ids, slot_bersih
) -> None:
    d, _, booked = await _book(
        client, pasien_account, make_patient, make_visit, service_ids, slot_bersih
    )
    bidan = {"Authorization": f"Bearer {bidan_token}"}

    res = await client.patch(
        f"/visits/{booked['id']}/status", json={"status": "diperiksa"}, headers=bidan
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["status"] == "diperiksa"
    assert body["started_at"] is not None
    assert body["started_at"].endswith("+07:00")
    assert body["finished_at"] is None
    assert set(body) == {
        "id", "patient", "service", "visit_date", "sesi", "queue_number",
        "status", "keluhan", "registered_at", "started_at", "finished_at",
    }

    await slot_bersih(d)


async def test_status_diperiksa_ke_selesai_isi_finished_at(
    client, bidan_token, pasien_account, make_patient, make_visit, service_ids, slot_bersih
) -> None:
    d, _, booked = await _book(
        client, pasien_account, make_patient, make_visit, service_ids, slot_bersih
    )
    bidan = {"Authorization": f"Bearer {bidan_token}"}

    await client.patch(
        f"/visits/{booked['id']}/status", json={"status": "diperiksa"}, headers=bidan
    )
    res = await client.patch(
        f"/visits/{booked['id']}/status", json={"status": "selesai"}, headers=bidan
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["status"] == "selesai"
    assert body["started_at"] is not None
    assert body["finished_at"] is not None
    # finished_at tidak lebih awal dari started_at
    from datetime import datetime as dt

    assert dt.fromisoformat(body["finished_at"]) >= dt.fromisoformat(body["started_at"])

    await slot_bersih(d)


async def test_status_lompat_dan_mundur_409(
    client, bidan_token, pasien_account, make_patient, make_visit, service_ids, slot_bersih
) -> None:
    d, _, booked = await _book(
        client, pasien_account, make_patient, make_visit, service_ids, slot_bersih
    )
    bidan = {"Authorization": f"Bearer {bidan_token}"}

    # antre -> selesai (lompat) ditolak
    res = await client.patch(
        f"/visits/{booked['id']}/status", json={"status": "selesai"}, headers=bidan
    )
    assert res.status_code == 409
    assert res.json()["code"] == "INVALID_STATUS_TRANSITION"

    # antre -> diperiksa (dua kali): yang kedua ditolak
    assert (
        await client.patch(
            f"/visits/{booked['id']}/status", json={"status": "diperiksa"}, headers=bidan
        )
    ).status_code == 200
    res2 = await client.patch(
        f"/visits/{booked['id']}/status", json={"status": "diperiksa"}, headers=bidan
    )
    assert res2.status_code == 409
    assert res2.json()["code"] == "INVALID_STATUS_TRANSITION"

    # selesai -> diperiksa (mundur) ditolak
    assert (
        await client.patch(
            f"/visits/{booked['id']}/status", json={"status": "selesai"}, headers=bidan
        )
    ).status_code == 200
    res3 = await client.patch(
        f"/visits/{booked['id']}/status", json={"status": "diperiksa"}, headers=bidan
    )
    assert res3.status_code == 409

    await slot_bersih(d)


async def test_status_kunjungan_batal_409(
    client, bidan_token, pasien_account, make_patient, make_visit, service_ids, slot_bersih
) -> None:
    d, _, booked = await _book(
        client, pasien_account, make_patient, make_visit, service_ids, slot_bersih
    )
    await client.post(f"/visits/{booked['id']}/cancel", headers=pasien_account["headers"])

    res = await client.patch(
        f"/visits/{booked['id']}/status",
        json={"status": "diperiksa"},
        headers={"Authorization": f"Bearer {bidan_token}"},
    )
    assert res.status_code == 409
    assert res.json()["code"] == "INVALID_STATUS_TRANSITION"

    await slot_bersih(d)


async def test_status_pasien_403_dan_target_invalid_422(
    client, bidan_token, pasien_account, make_patient, make_visit, service_ids, slot_bersih
) -> None:
    d, _, booked = await _book(
        client, pasien_account, make_patient, make_visit, service_ids, slot_bersih
    )
    headers = pasien_account["headers"]
    bidan = {"Authorization": f"Bearer {bidan_token}"}

    # Pasien tidak boleh mengubah status
    res = await client.patch(
        f"/visits/{booked['id']}/status", json={"status": "diperiksa"}, headers=headers
    )
    assert res.status_code == 403
    assert res.json()["code"] == "FORBIDDEN"

    # Target di luar enum / status batal tidak boleh lewat sini
    for target in ("antre", "batal", "ngawur"):
        bad = await client.patch(
            f"/visits/{booked['id']}/status", json={"status": target}, headers=bidan
        )
        assert bad.status_code == 422, target
        assert bad.json()["code"] == "VALIDATION_ERROR"

    await slot_bersih(d)


async def test_status_id_tidak_ada_404_dan_bukan_uuid_422(
    client, bidan_token
) -> None:
    bidan = {"Authorization": f"Bearer {bidan_token}"}
    res = await client.patch(
        f"/visits/{uuid.uuid4()}/status", json={"status": "diperiksa"}, headers=bidan
    )
    assert res.status_code == 404
    assert res.json()["code"] == "NOT_FOUND"

    res2 = await client.patch("/visits/1/status", json={"status": "diperiksa"}, headers=bidan)
    assert res2.status_code == 422
