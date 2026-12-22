"""Tests Registrasi Kunjungan (kontrak 6.1): booking + nomor antrean atomik."""

import asyncio
import uuid
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import func, select, update

from app.core.config import get_settings
from app.db import get_session_factory
from app.models import QueueCounter, Visit

pytestmark = pytest.mark.asyncio

TZ = ZoneInfo("Asia/Jakarta")


def _today() -> date:
    return datetime.now(TZ).date()


@pytest.fixture(autouse=True)
def kuota_nonaktif(monkeypatch):
    """Default test: kuota dimatikan (panjang sesi 0) agar sisa data run lain
    tidak mengganggu. Test kuota memanggil `set_kuota(...)` untuk menyalakannya."""
    base = get_settings()
    monkeypatch.setattr(
        "app.services.visit_service.get_settings",
        lambda: base.model_copy(
            update={"session_pagi_siang_minutes": 0, "session_sore_malam_minutes": 0}
        ),
    )


async def test_booking_201_bentuk_kontrak(
    client, pasien_account, make_patient, make_visit, service_ids
) -> None:
    p = await make_patient()
    code, body = await make_visit(p["id"], service_ids["IBU_HAMIL"], _today().isoformat())
    assert code == 201
    assert set(body) == {
        "id", "patient_id", "service", "visit_date", "sesi", "queue_number", "status"
    }
    assert set(body["service"]) == {"id", "nama"}
    assert body["service"]["id"] == service_ids["IBU_HAMIL"]
    assert body["patient_id"] == p["id"]
    assert body["sesi"] == "pagi_siang"
    assert body["status"] == "antre"
    assert isinstance(body["queue_number"], int) and body["queue_number"] >= 1


async def test_booking_keluhan_opsional(
    client, pasien_account, make_patient, make_visit, service_ids
) -> None:
    p = await make_patient()
    code, body = await make_visit(
        p["id"], service_ids["IMUNISASI"], _today().isoformat(), keluhan="Demam ringan"
    )
    assert code == 201


async def test_booking_pasien_lain_404(client, unique_username, make_visit, service_ids) -> None:
    """Pasien milik akun lain: 404 (bukan 403/403 kepemilikan bocor)."""
    # Buat akun kedua + profil
    other = f"o_{uuid.uuid4().hex[:12]}"
    await client.post(
        "/register",
        json={"nama_lengkap": "Orang Lain", "username": other, "password": "rahasia123"},
    )
    token = (await client.post(
        "/login", json={"username": other, "password": "rahasia123"}
    )).json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}
    res_p = await client.post(
        "/patients",
        json={
            "nama_lengkap": f"Pasien Orang Lain {uuid.uuid4().hex[:8]}",
            "tanggal_lahir": "1990-01-01",
            "jenis_kelamin": "L",
        },
        headers=headers,
    )
    other_patient_id = res_p.json()["id"]

    code, body = await make_visit(other_patient_id, service_ids["IBU_HAMIL"], _today().isoformat())
    assert code == 404
    assert body["code"] == "NOT_FOUND"


async def test_booking_service_tidak_ada_404(
    client, pasien_account, make_patient, make_visit
) -> None:
    p = await make_patient()
    code, body = await make_visit(p["id"], 9999, _today().isoformat())
    assert code == 404
    assert body["code"] == "NOT_FOUND"


async def test_booking_duplikat_409_dan_layanan_beda_boleh(
    client, pasien_account, make_patient, make_visit, service_ids
) -> None:
    p = await make_patient()
    d = _today().isoformat()
    code1, _ = await make_visit(p["id"], service_ids["IBU_HAMIL"], d)
    assert code1 == 201
    code2, body2 = await make_visit(p["id"], service_ids["IBU_HAMIL"], d)
    assert code2 == 409
    assert body2["code"] == "VISIT_DUPLICATE"
    # Layanan lain di hari sama: boleh
    code3, _ = await make_visit(p["id"], service_ids["IMUNISASI"], d)
    assert code3 == 201


@pytest.mark.parametrize("offset_days", [-1, 8])
async def test_booking_di_luar_jendela_422(
    client, pasien_account, make_patient, make_visit, service_ids, offset_days
) -> None:
    p = await make_patient()
    d = (_today() + timedelta(days=offset_days)).isoformat()
    code, body = await make_visit(p["id"], service_ids["IBU_HAMIL"], d)
    assert code == 422
    assert body["code"] == "VALIDATION_ERROR"


@pytest.mark.parametrize("offset_days", [0, 7])
async def test_booking_dalam_jendela_201(
    client, pasien_account, make_patient, make_visit, service_ids, offset_days
) -> None:
    p = await make_patient()
    d = (_today() + timedelta(days=offset_days)).isoformat()
    code, _ = await make_visit(p["id"], service_ids["USG"], d)
    assert code == 201


async def test_booking_sesi_invalid_422(
    client, pasien_account, make_patient, make_visit, service_ids
) -> None:
    p = await make_patient()
    res = await client.post(
        "/visits",
        json={
            "patient_id": p["id"],
            "service_id": service_ids["KB"],
            "visit_date": _today().isoformat(),
            "sesi": "malam",  # di luar enum
        },
        headers=pasien_account["headers"],
    )
    assert res.status_code == 422
    assert res.json()["code"] == "VALIDATION_ERROR"


async def test_bidan_tidak_bisa_booking(
    client, bidan_token, make_patient, service_ids, pasien_account
) -> None:
    p = await make_patient()
    res = await client.post(
        "/visits",
        json={
            "patient_id": p["id"],
            "service_id": service_ids["IBU_HAMIL"],
            "visit_date": _today().isoformat(),
            "sesi": "pagi_siang",
        },
        headers={"Authorization": f"Bearer {bidan_token}"},
    )
    assert res.status_code == 403


async def test_nomor_antrean_reset_per_tanggal_sesi(
    client, pasien_account, make_patient, make_visit, service_ids
) -> None:
    """Antrean berjalan per kombinasi tanggal + sesi (counter terpisah).

    Counter bertahan di DB antar run, jadi asersi memakai nomor relatif
    antar booking dalam test ini, bukan angka absolut.
    """
    p1 = await make_patient()
    p2 = await make_patient()
    d = _today().isoformat()

    code1, b1 = await make_visit(p1["id"], service_ids["IBU_HAMIL"], d)
    code2, b2 = await make_visit(p2["id"], service_ids["IBU_HAMIL"], d)
    assert (code1, code2) == (201, 201)
    assert b2["queue_number"] == b1["queue_number"] + 1

    # Sesi berbeda: counter-nya sendiri — dua booking di sesi itu berurutan
    code3, b3 = await make_visit(p1["id"], service_ids["KB"], d, sesi="sore_malam")
    code3b, b3b = await make_visit(p2["id"], service_ids["KB"], d, sesi="sore_malam")
    assert code3 == 201 and code3b == 201
    assert b3b["queue_number"] == b3["queue_number"] + 1

    # Tanggal berbeda: counter tanggal itu sendiri — nomor valid (>= 1)
    d2 = (_today() + timedelta(days=2)).isoformat()
    code4, b4 = await make_visit(p1["id"], service_ids["KB"], d2)
    assert code4 == 201
    assert b4["queue_number"] >= 1


async def test_nomor_tidak_dipakai_ulang_setelah_batal(
    client, pasien_account, make_patient, make_visit, service_ids
) -> None:
    """Kunjungan yang dibatalkan: nomornya tidak dipakai ulang (gap)."""
    from sqlalchemy import update

    from app.db import get_session_factory
    from app.models import Visit

    p = await make_patient()
    d = _today().isoformat()
    code1, b1 = await make_visit(p["id"], service_ids["IBU_HAMIL"], d)
    assert code1 == 201

    # Batalkan langsung di DB (endpoint cancel masuk Jira berikutnya)
    factory = get_session_factory()
    async with factory() as session:
        async with session.begin():
            await session.execute(
                update(Visit).where(Visit.id == b1["id"]).values(status="batal")
            )

    # Booking ulang layanan sama di hari sama: boleh (yang lama batal), nomor lanjut
    code2, b2 = await make_visit(p["id"], service_ids["IBU_HAMIL"], d)
    assert code2 == 201
    assert b2["queue_number"] > b1["queue_number"]


async def test_dua_booking_paralel_nomor_unik(
    client, pasien_account, make_patient, make_visit, service_ids
) -> None:
    """Dua request bersamaan di sesi sama: nomor harus unik & berurutan (atomic)."""
    p1 = await make_patient()
    p2 = await make_patient()
    d = (_today() + timedelta(days=3)).isoformat()  # tanggal segar agar counter bersih

    results = await asyncio.gather(
        make_visit(p1["id"], service_ids["USG"], d),
        make_visit(p2["id"], service_ids["USG"], d),
    )
    codes = [c for c, _ in results]
    assert codes == [201, 201], results
    numbers = sorted(body["queue_number"] for _, body in results)
    assert numbers[1] == numbers[0] + 1  # berurutan tanpa tabrakan


# ---------- Validasi jadwal: hari tutup (Jira 2.4.2) ----------


async def test_booking_hari_tutup_seharian_409(
    client, pasien_account, make_patient, make_visit, service_ids, slot_bersih, add_closure
) -> None:
    """clinic_closures dengan sesi NULL menutup semua sesi di tanggal itu."""
    d = _today() + timedelta(days=4)
    await slot_bersih(d)
    await add_closure(d, alasan="Libur nasional")

    p = await make_patient()
    code1, body1 = await make_visit(p["id"], service_ids["USG"], d.isoformat())
    assert code1 == 409
    assert body1["code"] == "CLINIC_CLOSED"
    code2, body2 = await make_visit(
        p["id"], service_ids["USG"], d.isoformat(), sesi="sore_malam"
    )
    assert code2 == 409
    assert body2["code"] == "CLINIC_CLOSED"

    await slot_bersih(d)  # bersihkan closure agar test lain tidak terpengaruh


async def test_booking_tutup_per_sesi_409(
    client, pasien_account, make_patient, make_visit, service_ids, slot_bersih, add_closure
) -> None:
    """Closure dengan sesi tertentu hanya memblokir sesi itu."""
    d = _today() + timedelta(days=5)
    await slot_bersih(d)
    await add_closure(d, sesi="pagi_siang", alasan="Bidan dinas luar")

    p = await make_patient()
    code1, body1 = await make_visit(p["id"], service_ids["USG"], d.isoformat())
    assert code1 == 409
    assert body1["code"] == "CLINIC_CLOSED"

    code2, body2 = await make_visit(
        p["id"], service_ids["USG"], d.isoformat(), sesi="sore_malam"
    )
    assert code2 == 201, body2

    await slot_bersih(d)


# ---------- Validasi jadwal: kuota sesi berbasis durasi ----------


async def test_kuota_sesi_penuh_409(
    client, pasien_account, make_patient, make_visit, service_ids, slot_bersih, set_kuota
) -> None:
    """Sisa waktu sesi 0: layanan berikutnya ditolak 409 QUOTA_EXCEEDED."""
    d = _today() + timedelta(days=6)
    await slot_bersih(d)
    set_kuota(pagi=60, toleransi=0)

    p1 = await make_patient()
    p2 = await make_patient()
    code1, body1 = await make_visit(p1["id"], service_ids["IBU_HAMIL"], d.isoformat())
    assert code1 == 201, body1  # 60 menit, sesi penuh

    code2, body2 = await make_visit(p2["id"], service_ids["BEROBAT"], d.isoformat())
    assert code2 == 409
    assert body2["code"] == "QUOTA_EXCEEDED"

    # Nomor antrean yang ditolak tidak terbakar: counter tetap 1
    async with get_session_factory()() as session:
        counter = await session.scalar(
            select(QueueCounter.last_number).where(
                QueueCounter.visit_date == d, QueueCounter.sesi == "pagi_siang"
            )
        )
        total = await session.scalar(
            select(func.count()).select_from(Visit).where(Visit.visit_date == d)
        )
    assert counter == 1
    assert total == 1

    await slot_bersih(d)


async def test_kuota_toleransi_melebihi_sesi(
    client, pasien_account, make_patient, make_visit, service_ids, slot_bersih, set_kuota
) -> None:
    """Toleransi X: layanan boleh masuk selama durasinya <= sisa + X."""
    d = _today() + timedelta(days=6)
    await slot_bersih(d)
    set_kuota(pagi=60, toleransi=45)

    p1 = await make_patient()
    p2 = await make_patient()
    p3 = await make_patient()
    code1, _ = await make_visit(p1["id"], service_ids["IBU_HAMIL"], d.isoformat())
    assert code1 == 201  # 60 menit, sisa 0
    # 45 menit <= 0 + 45 (toleransi) -> boleh
    code2, body2 = await make_visit(p2["id"], service_ids["BEROBAT"], d.isoformat())
    assert code2 == 201, body2
    # Sisa -45 + 45 = 0 -> 30 menit tidak muat
    code3, body3 = await make_visit(p3["id"], service_ids["KB"], d.isoformat())
    assert code3 == 409
    assert body3["code"] == "QUOTA_EXCEEDED"

    await slot_bersih(d)


async def test_kuota_tidak_bisa_ditembus_paralel(
    client, pasien_account, make_patient, make_visit, service_ids, slot_bersih, set_kuota
) -> None:
    """Dua booking bersamaan untuk sisa 60 menit: hanya satu yang masuk."""
    d = _today() + timedelta(days=6)
    await slot_bersih(d)
    set_kuota(pagi=60, toleransi=0)

    p1 = await make_patient()
    p2 = await make_patient()
    results = await asyncio.gather(
        make_visit(p1["id"], service_ids["IBU_HAMIL"], d.isoformat()),  # 60
        make_visit(p2["id"], service_ids["IMUNISASI"], d.isoformat()),  # 15
    )
    codes = sorted(code for code, _ in results)
    assert codes == [201, 409], results
    rejected = [body for code, body in results if code == 409][0]
    assert rejected["code"] == "QUOTA_EXCEEDED"

    # Serialisasi lewat lock queue_counters: tidak ada overbook, nomor tak terbakar
    async with get_session_factory()() as session:
        counter = await session.scalar(
            select(QueueCounter.last_number).where(
                QueueCounter.visit_date == d, QueueCounter.sesi == "pagi_siang"
            )
        )
    assert counter == 1

    await slot_bersih(d)


# ---------- Pembatalan kunjungan (kontrak 6.5, Jira 2.5.1) ----------


async def test_pasien_cancel_saat_antre_200_dan_nomor_tidak_dipakai_ulang(
    client, pasien_account, make_patient, make_visit, service_ids, slot_bersih
) -> None:
    """Cancel oleh pemilik: status batal, bentuk detail, nomor berikutnya lebih besar."""
    d = _today() + timedelta(days=5)
    await slot_bersih(d)
    p = await make_patient()
    code, booked = await make_visit(p["id"], service_ids["IBU_HAMIL"], d.isoformat())
    assert code == 201

    res = await client.post(
        f"/visits/{booked['id']}/cancel", headers=pasien_account["headers"]
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert set(body) == {
        "id", "patient", "service", "visit_date", "sesi", "queue_number",
        "status", "keluhan", "registered_at", "started_at", "finished_at",
    }
    assert body["status"] == "batal"
    assert body["patient"]["id"] == p["id"]
    assert body["patient"]["no_rm"] == p["no_rm"]
    assert set(body["service"]) == {"id", "nama"}

    # Nomor lama tidak dipakai ulang: booking ulang dapat nomor lebih besar
    code2, booked2 = await make_visit(p["id"], service_ids["IBU_HAMIL"], d.isoformat())
    assert code2 == 201
    assert booked2["queue_number"] > booked["queue_number"]

    await slot_bersih(d)


async def test_cancel_dua_kali_409(
    client, pasien_account, make_patient, make_visit, service_ids, slot_bersih
) -> None:
    d = _today() + timedelta(days=5)
    await slot_bersih(d)
    p = await make_patient()
    _, booked = await make_visit(p["id"], service_ids["USG"], d.isoformat())
    headers = pasien_account["headers"]
    assert (await client.post(f"/visits/{booked['id']}/cancel", headers=headers)).status_code == 200

    res = await client.post(f"/visits/{booked['id']}/cancel", headers=headers)
    assert res.status_code == 409
    assert res.json()["code"] == "VISIT_NOT_CANCELLABLE"

    await slot_bersih(d)


async def test_cancel_pasien_lain_404(
    client, pasien_account, make_patient, make_visit, service_ids, slot_bersih
) -> None:
    """Kunjungan milik akun lain: 404 (bukan 403), sesuai kontrak."""
    d = _today() + timedelta(days=5)
    await slot_bersih(d)
    p = await make_patient()
    _, booked = await make_visit(p["id"], service_ids["USG"], d.isoformat())

    other = f"o_{uuid.uuid4().hex[:12]}"
    await client.post(
        "/register",
        json={"nama_lengkap": "Orang Lain", "username": other, "password": "rahasia123"},
    )
    token = (
        await client.post("/login", json={"username": other, "password": "rahasia123"})
    ).json()["access_token"]

    res = await client.post(
        f"/visits/{booked['id']}/cancel",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert res.status_code == 404
    assert res.json()["code"] == "NOT_FOUND"

    await slot_bersih(d)


async def test_cancel_id_tidak_ada_404_dan_bukan_uuid_422(
    client, pasien_account
) -> None:
    headers = pasien_account["headers"]
    res = await client.post(f"/visits/{uuid.uuid4()}/cancel", headers=headers)
    assert res.status_code == 404

    res2 = await client.post("/visits/1/cancel", headers=headers)
    assert res2.status_code == 422
    assert res2.json()["code"] == "VALIDATION_ERROR"


async def test_pasien_cancel_saat_diperiksa_409(
    client, pasien_account, make_patient, make_visit, service_ids, slot_bersih
) -> None:
    """Pasien hanya boleh cancel saat `antre`; bidan boleh saat `diperiksa`."""
    d = _today() + timedelta(days=5)
    await slot_bersih(d)
    p = await make_patient()
    _, booked = await make_visit(p["id"], service_ids["USG"], d.isoformat())

    async with get_session_factory()() as session:
        async with session.begin():
            await session.execute(
                update(Visit).where(Visit.id == booked["id"]).values(status="diperiksa")
            )

    res = await client.post(
        f"/visits/{booked['id']}/cancel", headers=pasien_account["headers"]
    )
    assert res.status_code == 409
    assert res.json()["code"] == "VISIT_NOT_CANCELLABLE"

    await slot_bersih(d)


async def test_bidan_cancel_saat_diperiksa_200_dan_selesai_409(
    client, bidan_token, pasien_account, make_patient, make_visit, service_ids, slot_bersih
) -> None:
    d = _today() + timedelta(days=5)
    await slot_bersih(d)
    bidan = {"Authorization": f"Bearer {bidan_token}"}

    p1 = await make_patient()
    _, booked1 = await make_visit(p1["id"], service_ids["USG"], d.isoformat())
    async with get_session_factory()() as session:
        async with session.begin():
            await session.execute(
                update(Visit).where(Visit.id == booked1["id"]).values(status="diperiksa")
            )
    res = await client.post(f"/visits/{booked1['id']}/cancel", headers=bidan)
    assert res.status_code == 200, res.text
    assert res.json()["status"] == "batal"

    # Status selesai tidak bisa dibatalkan siapa pun
    p2 = await make_patient()
    _, booked2 = await make_visit(p2["id"], service_ids["USG"], d.isoformat())
    async with get_session_factory()() as session:
        async with session.begin():
            await session.execute(
                update(Visit).where(Visit.id == booked2["id"]).values(status="selesai")
            )
    res2 = await client.post(f"/visits/{booked2['id']}/cancel", headers=bidan)
    assert res2.status_code == 409
    assert res2.json()["code"] == "VISIT_NOT_CANCELLABLE"

    await slot_bersih(d)


async def test_cancel_membebaskan_kuota_sesi(
    client, pasien_account, make_patient, make_visit, service_ids, slot_bersih, set_kuota
) -> None:
    """Kunjungan batal tidak dihitung kuota, jadi slot bisa dipakai lagi."""
    d = _today() + timedelta(days=5)
    await slot_bersih(d)
    set_kuota(pagi=60, toleransi=0)

    p1 = await make_patient()
    p2 = await make_patient()
    _, booked = await make_visit(p1["id"], service_ids["IBU_HAMIL"], d.isoformat())
    # Sesi penuh: booking berikutnya ditolak
    code, body = await make_visit(p2["id"], service_ids["BEROBAT"], d.isoformat())
    assert code == 409 and body["code"] == "QUOTA_EXCEEDED"

    # Setelah dibatalkan, slot terbebas
    assert (
        await client.post(
            f"/visits/{booked['id']}/cancel", headers=pasien_account["headers"]
        )
    ).status_code == 200
    code2, _ = await make_visit(p2["id"], service_ids["BEROBAT"], d.isoformat())
    assert code2 == 201

    await slot_bersih(d)


# ---------- Persalinan: khusus walk-in (kontrak 6.8) ----------


def _sesi_sekarang() -> str:
    return "pagi_siang" if datetime.now(TZ).hour < 12 else "sore_malam"


async def _walk_in(client, bidan_token, patient_id, **kw):
    return await client.post(
        "/visits/walk-in",
        json={"patient_id": patient_id, **kw},
        headers={"Authorization": f"Bearer {bidan_token}"},
    )


async def test_persalinan_tetap_bisa_daftar_saat_sesi_penuh(
    make_patient, make_visit, service_ids, slot_bersih, set_kuota
) -> None:
    """Persalinan (durasi 0) tetap bisa dibooking lewat aplikasi meski kuota penuh."""
    d = _today() + timedelta(days=5)
    await slot_bersih(d)
    set_kuota(pagi=60, toleransi=0)

    p1 = await make_patient()
    p2 = await make_patient()
    code1, _ = await make_visit(p1["id"], service_ids["IBU_HAMIL"], d.isoformat())
    assert code1 == 201  # sesi terpakai 60/60

    code2, body2 = await make_visit(
        p2["id"], service_ids["IBU_BERSALIN"], d.isoformat()
    )
    assert code2 == 201, body2
    assert body2["service"]["id"] == service_ids["IBU_BERSALIN"]

    await slot_bersih(d)


async def test_persalinan_tetap_bisa_daftar_saat_sisa_negatif(
    make_patient, make_visit, service_ids, slot_bersih, set_kuota
) -> None:
    """Saat sisa kuota negatif, layanan berdurasi ditolak tapi persalinan lolos."""
    d = _today() + timedelta(days=5)
    await slot_bersih(d)
    set_kuota(pagi=60, toleransi=45)

    p1 = await make_patient()
    p2 = await make_patient()
    p3 = await make_patient()
    assert (await make_visit(p1["id"], service_ids["IBU_HAMIL"], d.isoformat()))[0] == 201
    assert (await make_visit(p2["id"], service_ids["BEROBAT"], d.isoformat()))[0] == 201

    code_kb, body_kb = await make_visit(p3["id"], service_ids["KB"], d.isoformat())
    assert code_kb == 409, body_kb
    assert body_kb["code"] == "QUOTA_EXCEEDED"

    p4 = await make_patient()
    code, body = await make_visit(p4["id"], service_ids["IBU_BERSALIN"], d.isoformat())
    assert code == 201, body

    await slot_bersih(d)


async def test_persalinan_di_hari_tutup_tetap_409(
    make_patient, make_visit, service_ids, slot_bersih, add_closure
) -> None:
    """Booking aplikasi tetap menghormati hari tutup, termasuk persalinan."""
    d = _today() + timedelta(days=5)
    await slot_bersih(d)
    await add_closure(d, alasan="Libur nasional")

    p = await make_patient()
    code, body = await make_visit(p["id"], service_ids["IBU_BERSALIN"], d.isoformat())
    assert code == 409
    assert body["code"] == "CLINIC_CLOSED"

    await slot_bersih(d)


async def test_walkin_201_langsung_diperiksa(
    client, bidan_token, make_patient, service_ids, slot_bersih
) -> None:
    """Bidan daftarkan persalinan: status diperiksa, hari ini, sesi berjalan."""
    today = _today()
    await slot_bersih(today)
    bidan = {"Authorization": f"Bearer {bidan_token}"}
    p = await make_patient()

    res = await _walk_in(client, bidan_token, p["id"], keluhan="Mau bersalin")
    assert res.status_code == 201, res.text
    body = res.json()
    assert set(body) == {
        "id", "patient_id", "service", "visit_date", "sesi", "queue_number", "status"
    }
    assert body["status"] == "diperiksa"
    assert body["visit_date"] == today.isoformat()
    assert body["sesi"] == _sesi_sekarang()
    assert body["service"]["id"] == service_ids["IBU_BERSALIN"]
    assert body["queue_number"] >= 1

    # started_at terisi, keluhan tersimpan
    detail = (await client.get(f"/visits/{body['id']}", headers=bidan)).json()
    assert detail["started_at"] is not None
    assert detail["keluhan"] == "Mau bersalin"

    # Langsung tampil sebagai sedang diperiksa di antrean
    q = await client.get(
        f"/queue?visit_date={today.isoformat()}&sesi={body['sesi']}", headers=bidan
    )
    assert q.status_code == 200
    assert q.json()["sedang_diperiksa"]["visit_id"] == body["id"]

    await slot_bersih(today)


async def test_walkin_hanya_bidan_403(
    client, pasien_account, make_patient, slot_bersih
) -> None:
    today = _today()
    await slot_bersih(today)
    p = await make_patient()
    res = await client.post(
        "/visits/walk-in",
        json={"patient_id": p["id"]},
        headers=pasien_account["headers"],
    )
    assert res.status_code == 403
    assert res.json()["code"] == "FORBIDDEN"
    await slot_bersih(today)


async def test_walkin_pasien_tidak_ada_404(
    client, bidan_token, slot_bersih
) -> None:
    today = _today()
    await slot_bersih(today)
    res = await _walk_in(client, bidan_token, str(uuid.uuid4()))
    assert res.status_code == 404
    assert res.json()["code"] == "NOT_FOUND"
    await slot_bersih(today)


async def test_walkin_duplikat_409(
    client, bidan_token, make_patient, slot_bersih
) -> None:
    today = _today()
    await slot_bersih(today)
    p = await make_patient()
    assert (await _walk_in(client, bidan_token, p["id"])).status_code == 201
    res = await _walk_in(client, bidan_token, p["id"])
    assert res.status_code == 409
    assert res.json()["code"] == "VISIT_DUPLICATE"
    await slot_bersih(today)


async def test_walkin_abaikan_hari_tutup_dan_kuota_penuh(
    client,
    bidan_token,
    make_patient,
    slot_bersih,
    add_closure,
    set_kuota,
) -> None:
    """Darurat tetap diterima walau klinik tutup dan sesi penuh."""
    today = _today()
    await slot_bersih(today)
    await add_closure(today, alasan="Libur nasional")
    set_kuota(pagi=15, sore=15, toleransi=0)
    p = await make_patient()

    res = await _walk_in(client, bidan_token, p["id"])
    assert res.status_code == 201, res.text

    await slot_bersih(today)


async def test_timestamp_response_pakai_zona_jakarta(
    client, pasien_account, make_patient, make_visit, service_ids, slot_bersih
) -> None:
    """Kontrak §1: waktu ISO 8601 dengan offset +07:00, bukan UTC 'Z'."""
    d = _today() + timedelta(days=6)
    await slot_bersih(d)
    p = await make_patient()
    _, booked = await make_visit(p["id"], service_ids["USG"], d.isoformat(), sesi="sore_malam")
    res = await client.post(
        f"/visits/{booked['id']}/cancel", headers=pasien_account["headers"]
    )
    assert res.status_code == 200
    registered = res.json()["registered_at"]
    assert registered.endswith("+07:00"), registered
    assert not registered.endswith("Z")

    # Nilai yang sama dengan versi UTC-nya (hanya zona yang berbeda)
    from datetime import datetime as dt

    parsed = dt.fromisoformat(registered)
    assert parsed.utcoffset().total_seconds() == 7 * 3600

    await slot_bersih(d)


async def test_panjang_sesi_sesuai_jam_praktik() -> None:
    """Kunci jam praktik: pagi 09:00-12:00 (180), sore 17:00-21:00 (240).

    Test ini menjaga agar koreksi jam tidak diam-diam kembali ke angka lama.
    """
    from app.core.config import Settings

    default = Settings()
    assert default.session_pagi_siang_minutes == 180
    assert default.session_sore_malam_minutes == 240

    aktif = get_settings()
    assert aktif.session_pagi_siang_minutes == 180, (
        "SESSION_PAGI_SIANG_MINUTES di .env harus 180 (09:00-12:00)"
    )
    assert aktif.session_sore_malam_minutes == 240, (
        "SESSION_SORE_MALAM_MINUTES di .env harus 240 (17:00-21:00)"
    )


# ---------- Estimasi waktu tunggu (kontrak 6.4, Jira 2.5.2) ----------


async def test_estimasi_nomor_pertama_tanpa_antrean_di_depan(
    client, pasien_account, make_patient, make_visit, service_ids, slot_bersih
) -> None:
    d = _today() + timedelta(days=6)
    await slot_bersih(d)
    p = await make_patient()
    _, booked = await make_visit(p["id"], service_ids["USG"], d.isoformat(), sesi="sore_malam")

    res = await client.get(
        f"/estimation?visit_id={booked['id']}", headers=pasien_account["headers"]
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert set(body) == {
        "visit_id", "queue_number", "sesi", "status",
        "antrean_di_depan", "estimasi_menit", "perkiraan_dipanggil",
    }
    assert body["visit_id"] == booked["id"]
    assert body["antrean_di_depan"] == 0
    assert body["estimasi_menit"] == 0
    assert body["status"] == "antre"

    await slot_bersih(d)


async def test_estimasi_jumlah_durasi_antrean_di_depan(
    client, pasien_account, make_patient, make_visit, service_ids, slot_bersih
) -> None:
    """Nomor 3: di depan ada IBU_HAMIL(60) + IMUNISASI(15) = 75 menit."""
    d = _today() + timedelta(days=6)
    await slot_bersih(d)
    p1 = await make_patient()
    p2 = await make_patient()
    p3 = await make_patient()
    _, b1 = await make_visit(p1["id"], service_ids["IBU_HAMIL"], d.isoformat(), sesi="sore_malam")
    _, b2 = await make_visit(p2["id"], service_ids["IMUNISASI"], d.isoformat(), sesi="sore_malam")
    _, b3 = await make_visit(p3["id"], service_ids["KB"], d.isoformat(), sesi="sore_malam")
    assert [b1["queue_number"], b2["queue_number"], b3["queue_number"]] == [1, 2, 3]

    res = await client.get(
        f"/estimation?visit_id={b3['id']}", headers=pasien_account["headers"]
    )
    body = res.json()
    assert body["queue_number"] == 3
    assert body["antrean_di_depan"] == 2
    assert body["estimasi_menit"] == 75

    # Nomor 2: hanya IBU_HAMIL di depan
    res2 = await client.get(
        f"/estimation?visit_id={b2['id']}", headers=pasien_account["headers"]
    )
    assert res2.json()["estimasi_menit"] == 60
    assert res2.json()["antrean_di_depan"] == 1

    await slot_bersih(d)


async def test_estimasi_pasien_diperiksa_dihitung_penuh(
    client, pasien_account, make_patient, make_visit, service_ids, slot_bersih
) -> None:
    """Sesuai kontrak: yang sedang `diperiksa` dihitung penuh durasinya."""
    d = _today() + timedelta(days=6)
    await slot_bersih(d)
    p1 = await make_patient()
    p2 = await make_patient()
    _, b1 = await make_visit(p1["id"], service_ids["IBU_HAMIL"], d.isoformat(), sesi="sore_malam")
    _, b2 = await make_visit(p2["id"], service_ids["KB"], d.isoformat(), sesi="sore_malam")

    async with get_session_factory()() as session:
        async with session.begin():
            await session.execute(
                update(Visit).where(Visit.id == b1["id"]).values(status="diperiksa")
            )

    res = await client.get(
        f"/estimation?visit_id={b2['id']}", headers=pasien_account["headers"]
    )
    body = res.json()
    assert body["antrean_di_depan"] == 1
    assert body["estimasi_menit"] == 60  # IBU_HAMIL dihitung penuh

    # Kunjungan yang sedang diperiksa tetap bisa melihat estimasinya sendiri
    res_self = await client.get(
        f"/estimation?visit_id={b1['id']}", headers=pasien_account["headers"]
    )
    assert res_self.status_code == 200
    assert res_self.json()["status"] == "diperiksa"
    assert res_self.json()["estimasi_menit"] == 0

    await slot_bersih(d)


async def test_estimasi_kunjungan_batal_tidak_dihitung(
    client, pasien_account, make_patient, make_visit, service_ids, slot_bersih
) -> None:
    """Kunjungan batal tidak memakan waktu antrean."""
    d = _today() + timedelta(days=6)
    await slot_bersih(d)
    p1 = await make_patient()
    p2 = await make_patient()
    _, b1 = await make_visit(p1["id"], service_ids["IBU_HAMIL"], d.isoformat(), sesi="sore_malam")
    _, b2 = await make_visit(p2["id"], service_ids["KB"], d.isoformat(), sesi="sore_malam")
    assert (
        await client.post(f"/visits/{b1['id']}/cancel", headers=pasien_account["headers"])
    ).status_code == 200

    res = await client.get(
        f"/estimation?visit_id={b2['id']}", headers=pasien_account["headers"]
    )
    body = res.json()
    assert body["antrean_di_depan"] == 0
    assert body["estimasi_menit"] == 0

    await slot_bersih(d)


async def test_estimasi_perkiraan_dipanggil_dari_awal_sesi(
    client, pasien_account, make_patient, make_visit, service_ids, slot_bersih
) -> None:
    """Tanggal depan: `perkiraan_dipanggil` = awal sesi + estimasi, bukan sekarang."""
    d = _today() + timedelta(days=6)
    await slot_bersih(d)
    p1 = await make_patient()
    p2 = await make_patient()
    await make_visit(p1["id"], service_ids["IBU_HAMIL"], d.isoformat(), sesi="sore_malam")
    _, b2 = await make_visit(p2["id"], service_ids["KB"], d.isoformat(), sesi="sore_malam")

    res = await client.get(
        f"/estimation?visit_id={b2['id']}", headers=pasien_account["headers"]
    )
    body = res.json()
    assert body["estimasi_menit"] == 60

    teks = body["perkiraan_dipanggil"]
    assert teks == f"{d.isoformat()}T18:00:00+07:00", teks
    assert datetime.fromisoformat(teks) == datetime.combine(
        d, time(17, 0), tzinfo=TZ
    ) + timedelta(minutes=60)

    await slot_bersih(d)


async def test_perkiraan_dipanggil_tiga_kondisi() -> None:
    """Unit test helper: sebelum sesi, sesi berjalan, sesi sudah lewat."""
    from app.services.visit_service import _perkiraan_dipanggil

    d = date(2026, 12, 16)
    besok_pagi = datetime.combine(d, time(9, 0), tzinfo=TZ)
    sore = datetime.combine(d, time(17, 0), tzinfo=TZ)

    # 1. Booking malam sebelumnya, sesi pagi besok, antrean 0 -> jam buka
    malam = datetime.combine(d - timedelta(days=1), time(23, 0), tzinfo=TZ)
    assert _perkiraan_dipanggil(d, "pagi_siang", 0, now=malam) == besok_pagi

    # 2. Sesi berjalan (10:30) -> sekarang + estimasi
    siang = datetime.combine(d, time(10, 30), tzinfo=TZ)
    assert _perkiraan_dipanggil(d, "pagi_siang", 30, now=siang) == datetime.combine(
        d, time(11, 0), tzinfo=TZ
    )

    # 3. Sesi sudah lewat (13:00) -> tetap sekarang + estimasi
    assert _perkiraan_dipanggil(d, "pagi_siang", 15, now=sore) == sore + timedelta(
        minutes=15
    )

    # 4. Microsecond dibuang
    now = datetime.combine(d, time(9, 0), tzinfo=TZ).replace(microsecond=123456)
    assert _perkiraan_dipanggil(d, "pagi_siang", 0, now=now).microsecond == 0


async def test_estimasi_akses_dan_error(
    client, pasien_account, bidan_token, make_patient, make_visit, service_ids, slot_bersih
) -> None:
    d = _today() + timedelta(days=6)
    await slot_bersih(d)
    p = await make_patient()
    _, booked = await make_visit(p["id"], service_ids["USG"], d.isoformat(), sesi="sore_malam")

    # Bidan boleh melihat
    res_bidan = await client.get(
        f"/estimation?visit_id={booked['id']}",
        headers={"Authorization": f"Bearer {bidan_token}"},
    )
    assert res_bidan.status_code == 200

    # Kunjungan milik akun lain -> 404
    other = f"o_{uuid.uuid4().hex[:12]}"
    await client.post(
        "/register",
        json={"nama_lengkap": "Orang Lain", "username": other, "password": "rahasia123"},
    )
    token = (
        await client.post("/login", json={"username": other, "password": "rahasia123"})
    ).json()["access_token"]
    res_other = await client.get(
        f"/estimation?visit_id={booked['id']}",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert res_other.status_code == 404

    # Id tidak ada -> 404; bukan UUID -> 422; tanpa visit_id -> 422
    assert (
        await client.get(
            f"/estimation?visit_id={uuid.uuid4()}", headers=pasien_account["headers"]
        )
    ).status_code == 404
    res_bad = await client.get("/estimation?visit_id=1", headers=pasien_account["headers"])
    assert res_bad.status_code == 422
    assert res_bad.json()["code"] == "VALIDATION_ERROR"
    assert (
        await client.get("/estimation", headers=pasien_account["headers"])
    ).status_code == 422

    # Status selesai/batal -> 404
    async with get_session_factory()() as session:
        async with session.begin():
            await session.execute(
                update(Visit).where(Visit.id == booked["id"]).values(status="selesai")
            )
    assert (
        await client.get(
            f"/estimation?visit_id={booked['id']}", headers=pasien_account["headers"]
        )
    ).status_code == 404

    await slot_bersih(d)
