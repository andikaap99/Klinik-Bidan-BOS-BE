"""Tests antrian aktif (kontrak 6.7, Jira 3.2.2 poin 4)."""

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

pytestmark = pytest.mark.asyncio

TZ = ZoneInfo("Asia/Jakarta")


def _today():
    return datetime.now(TZ).date()


async def _bidan_headers(client, bidan_token: str) -> dict:
    return {"Authorization": f"Bearer {bidan_token}"}


async def test_queue_kosong(
    client, bidan_token, slot_bersih
) -> None:
    d = _today() + timedelta(days=5)
    await slot_bersih(d)

    res = await client.get(
        f"/queue?visit_date={d.isoformat()}&sesi=sore_malam",
        headers=await _bidan_headers(client, bidan_token),
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["visit_date"] == d.isoformat()
    assert body["sesi"] == "sore_malam"
    assert body["sedang_diperiksa"] is None
    assert body["items"] == []

    await slot_bersih(d)


async def test_queue_sedang_diperiksa_dan_items_urut(
    client, bidan_token, pasien_account, make_patient, make_visit, service_ids, slot_bersih
) -> None:
    d = _today() + timedelta(days=5)
    await slot_bersih(d)

    p1 = await make_patient()
    p2 = await make_patient()
    p3 = await make_patient()
    _, b1 = await make_visit(
        p1["id"], service_ids["IBU_HAMIL"], d.isoformat(), sesi="sore_malam", keluhan="Kontrol"
    )
    _, b2 = await make_visit(
        p2["id"], service_ids["IMUNISASI"], d.isoformat(), sesi="sore_malam", keluhan="Demam"
    )
    _, b3 = await make_visit(
        p3["id"], service_ids["KB"], d.isoformat(), sesi="sore_malam"
    )

    bidan = await _bidan_headers(client, bidan_token)

    # b1 diperiksa -> keluar dari items, masuk sedang_diperiksa
    await client.patch(f"/visits/{b1['id']}/status", json={"status": "diperiksa"}, headers=bidan)

    res = await client.get(f"/queue?visit_date={d.isoformat()}&sesi=sore_malam", headers=bidan)
    body = res.json()
    assert body["sedang_diperiksa"]["visit_id"] == b1["id"]
    assert body["sedang_diperiksa"]["queue_number"] == b1["queue_number"]
    assert body["sedang_diperiksa"]["patient"]["no_rm"] == p1["no_rm"]
    assert set(body["sedang_diperiksa"]) == {
        "visit_id", "queue_number", "patient", "service"
    }

    assert [i["visit_id"] for i in body["items"]] == [b2["id"], b3["id"]]
    assert [i["queue_number"] for i in body["items"]] == [2, 3]
    item = body["items"][0]
    assert set(item) == {
        "visit_id", "queue_number", "patient", "service", "status", "keluhan", "estimasi_menit"
    }
    assert item["status"] == "antre"
    assert item["keluhan"] == "Demam"
    # b1 (60 menit) sedang diperiksa di depan b2
    assert item["estimasi_menit"] == 60

    # Selesai -> hilang dari antrian
    await client.patch(f"/visits/{b1['id']}/status", json={"status": "selesai"}, headers=bidan)
    res2 = await client.get(f"/queue?visit_date={d.isoformat()}&sesi=sore_malam", headers=bidan)
    assert res2.json()["sedang_diperiksa"] is None
    assert len(res2.json()["items"]) == 2

    await slot_bersih(d)


async def test_queue_default_sesi_pagi_siang_dan_tanggal_hari_ini(
    client, bidan_token, pasien_account, make_patient, make_visit, service_ids, slot_bersih
) -> None:
    today = _today()
    await slot_bersih(today)
    p = await make_patient()
    await make_visit(p["id"], service_ids["USG"], today.isoformat(), sesi="pagi_siang")
    await make_visit(p["id"], service_ids["KB"], today.isoformat(), sesi="sore_malam")

    bidan = await _bidan_headers(client, bidan_token)
    res = await client.get("/queue", headers=bidan)
    assert res.status_code == 200
    body = res.json()
    assert body["visit_date"] == today.isoformat()
    assert body["sesi"] == "pagi_siang"  # default
    assert len(body["items"]) == 1
    assert body["items"][0]["service"]["id"] == service_ids["USG"]

    # Sesi sore dipilih eksplisit
    res2 = await client.get("/queue?sesi=sore_malam", headers=bidan)
    assert res2.json()["sesi"] == "sore_malam"
    assert len(res2.json()["items"]) == 1
    assert res2.json()["items"][0]["service"]["id"] == service_ids["KB"]

    await slot_bersih(today)


async def test_queue_isolasi_tanggal_dan_sesi(
    client, bidan_token, pasien_account, make_patient, make_visit, service_ids, slot_bersih
) -> None:
    """Kunjungan tanggal/sesi lain tidak ikut tampil."""
    d1 = _today() + timedelta(days=4)
    d2 = _today() + timedelta(days=5)
    await slot_bersih(d1)
    await slot_bersih(d2)

    p = await make_patient()
    await make_visit(p["id"], service_ids["USG"], d1.isoformat(), sesi="sore_malam")
    await make_visit(p["id"], service_ids["KB"], d2.isoformat(), sesi="sore_malam")

    bidan = await _bidan_headers(client, bidan_token)
    res = await client.get(f"/queue?visit_date={d1.isoformat()}&sesi=sore_malam", headers=bidan)
    assert len(res.json()["items"]) == 1
    assert res.json()["items"][0]["service"]["id"] == service_ids["USG"]

    await slot_bersih(d1)
    await slot_bersih(d2)


async def test_queue_batal_tidak_tampil(
    client, bidan_token, pasien_account, make_patient, make_visit, service_ids, slot_bersih
) -> None:
    d = _today() + timedelta(days=5)
    await slot_bersih(d)
    p1 = await make_patient()
    p2 = await make_patient()
    _, b1 = await make_visit(p1["id"], service_ids["USG"], d.isoformat(), sesi="sore_malam")
    await make_visit(p2["id"], service_ids["KB"], d.isoformat(), sesi="sore_malam")
    await client.post(f"/visits/{b1['id']}/cancel", headers=pasien_account["headers"])

    bidan = await _bidan_headers(client, bidan_token)
    res = await client.get(f"/queue?visit_date={d.isoformat()}&sesi=sore_malam", headers=bidan)
    body = res.json()
    assert len(body["items"]) == 1
    assert body["items"][0]["visit_id"] != b1["id"]

    await slot_bersih(d)


async def test_queue_pasien_403_dan_tanpa_token_401(
    client, pasien_account
) -> None:
    res = await client.get("/queue", headers=pasien_account["headers"])
    assert res.status_code == 403
    assert res.json()["code"] == "FORBIDDEN"

    res2 = await client.get("/queue")
    assert res2.status_code == 401


async def test_queue_param_invalid_422(client, bidan_token) -> None:
    bidan = await _bidan_headers(client, bidan_token)
    for q in ("sesi=malam", "visit_date=kemarin", "visit_date=2026-13-45"):
        res = await client.get(f"/queue?{q}", headers=bidan)
        assert res.status_code == 422, q
        assert res.json()["code"] == "VALIDATION_ERROR"


async def test_queue_tidak_bocorkan_identitas_sensitif(
    client, bidan_token, pasien_account, make_patient, make_visit, service_ids, slot_bersih
) -> None:
    """Antrean hanya memuat id, no_rm, nama — tanpa NIK/alamat/WA."""
    d = _today() + timedelta(days=5)
    await slot_bersih(d)
    p = await make_patient(nik="3174999988887777", nomor_wa="081234567890", alamat="Jl. Rahasia")
    await make_visit(p["id"], service_ids["USG"], d.isoformat(), sesi="sore_malam")

    bidan = await _bidan_headers(client, bidan_token)
    body = (
        await client.get(f"/queue?visit_date={d.isoformat()}&sesi=sore_malam", headers=bidan)
    ).json()
    pasien = body["items"][0]["patient"]
    assert set(pasien) == {"id", "no_rm", "nama_lengkap"}
    teks = str(body)
    assert "3174999988887777" not in teks
    assert "Jl. Rahasia" not in teks
    assert "081234567890" not in teks

    await slot_bersih(d)