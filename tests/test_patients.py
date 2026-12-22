"""Tests Profil Pasien (kontrak bagian 4).

Butuh PostgreSQL compose berjalan + `alembic upgrade head`.
"""

import uuid

import pytest

pytestmark = pytest.mark.asyncio

# NIK dan tanggal lahir yang dipakai antar test HARUS unik agar deteksi
# duplikat tidak salah tembak dengan test lain yang lama tersimpan di DB.
NAMA_BAYI = "Bayi Test Ragil"


def nik_unik() -> str:
    """16 digit angka murni (NIK tidak boleh mengandung huruf a-f)."""
    import uuid as uuid_mod

    return "3174" + str(uuid_mod.uuid4().int)[:12]


# ---------- POST /patients ----------


async def test_create_201_lengkap_dan_no_rm(client, pasien_account, make_patient) -> None:
    nik = nik_unik()
    nama = f"Siti {uuid.uuid4().hex[:8]}"
    p = await make_patient(
        nik=nik,
        nama_lengkap=nama,
        nomor_wa="081234567890",
        alamat="Jl. Melati No. 5",
    )
    # Bentuk kontrak: objek Pasien lengkap, tanpa data internal
    assert set(p) == {
        "id", "no_rm", "nik", "nama_lengkap", "tanggal_lahir", "jenis_kelamin",
        "nama_penanggung_jawab", "nomor_wa", "alamat",
    }
    assert p["nik"] == nik
    assert p["nama_lengkap"] == nama
    assert p["nomor_wa"] == "081234567890"
    # no_rm otomatis dari sequence: RM-000001 dst
    import re

    assert re.fullmatch(r"RM-\d{6}", p["no_rm"]), p["no_rm"]


async def test_create_minimal(client, pasien_account, make_patient) -> None:
    p = await make_patient(nik=None, nama_lengkap=f"Bayi {uuid.uuid4().hex[:8]}",
                          nama_penanggung_jawab=None, nomor_wa=None, alamat=None)
    assert p["nik"] is None
    assert p["nama_penanggung_jawab"] is None


@pytest.mark.parametrize(
    "field,value",
    [
        ("nik", "12345"),  # bukan 16 digit
        ("nik", "3174012345678901a"),  # ada huruf
        ("jenis_kelamin", "X"),  # di luar L/P
        ("nama_lengkap", ""),  # kosong
        ("nomor_wa", "12345"),  # bukan format WA
    ],
)
async def test_create_validation_422(client, pasien_account, field, value) -> None:
    res = await client.post(
        "/patients",
        json={
            "nama_lengkap": "Dewi",
            "tanggal_lahir": "1995-04-12",
            "jenis_kelamin": "P",
            field: value,
        },
        headers=pasien_account["headers"],
    )
    assert res.status_code == 422
    assert res.json()["code"] == "VALIDATION_ERROR"


async def test_create_bidan_201_tanpa_akun(client, bidan_token: str) -> None:
    """Bidan boleh membuat profil (walk-in darurat); profilnya tanpa akun."""
    from sqlalchemy import select

    from app.db import get_session_factory
    from app.models import Patient

    nama = f"Ibu Darurat {uuid.uuid4().hex[:8]}"
    res = await client.post(
        "/patients",
        json={
            "nama_lengkap": nama,
            "tanggal_lahir": "1995-04-12",
            "jenis_kelamin": "P",
        },
        headers={"Authorization": f"Bearer {bidan_token}"},
    )
    assert res.status_code == 201, res.text
    body = res.json()
    assert set(body) == {
        "id", "no_rm", "nik", "nama_lengkap", "tanggal_lahir", "jenis_kelamin",
        "nama_penanggung_jawab", "nomor_wa", "alamat",
    }
    assert body["nama_lengkap"] == nama
    async with get_session_factory()() as session:
        user_id = await session.scalar(
            select(Patient.user_id).where(Patient.id == uuid.UUID(body["id"]))
        )
    assert user_id is None


async def test_duplicate_nik_409(client, pasien_account, make_patient) -> None:
    nik = nik_unik()
    await make_patient(nik=nik)
    res = await client.post(
        "/patients",
        json={
            "nik": nik,
            "nama_lengkap": "Nama Lain",
            "tanggal_lahir": "1990-01-01",
            "jenis_kelamin": "P",
        },
        headers=pasien_account["headers"],
    )
    assert res.status_code == 409
    body = res.json()
    assert body["code"] == "PATIENT_EXISTS"
    # Pesan umum, tidak membocorkan pemilik data
    assert body["message"] == "Data sudah terdaftar, hubungi klinik"


async def test_duplicate_nik_lintas_akun_409(client, unique_username, make_patient) -> None:
    nik = nik_unik()
    await make_patient(nik=nik)
    # Akun kedua
    other = f"o_{uuid.uuid4().hex[:12]}"
    await client.post(
        "/register",
        json={"nama_lengkap": "Orang Lain", "username": other, "password": "rahasia123"},
    )
    token = (await client.post(
        "/login", json={"username": other, "password": "rahasia123"}
    )).json()["access_token"]
    res = await client.post(
        "/patients",
        json={
            "nik": nik,
            "nama_lengkap": "Orang Lain Juga",
            "tanggal_lahir": "1992-02-02",
            "jenis_kelamin": "P",
        },
        headers={"Authorization": f"Bearer {token}"},
    )
    assert res.status_code == 409
    assert res.json()["code"] == "PATIENT_EXISTS"


async def test_duplicate_baby_combo_409(client, pasien_account, make_patient) -> None:
    """Tanpa NIK: nama + tanggal lahir + penanggung jawab sama -> 409."""
    guardian = f"PJ-{uuid.uuid4().hex[:8]}"
    body = {
        "nama_lengkap": NAMA_BAYI,
        "tanggal_lahir": "2026-01-05",
        "jenis_kelamin": "L",
        "nama_penanggung_jawab": guardian,
    }
    await make_patient(**body)
    # Nama beda huruf besar/kecil tetap terdeteksi
    body2 = {**body, "nama_lengkap": NAMA_BAYI.upper()}
    res = await client.post(
        "/patients", json=body2, headers=pasien_account["headers"]
    )
    assert res.status_code == 409
    assert res.json()["code"] == "PATIENT_EXISTS"


async def test_baby_combo_penanggung_jawab_beda_boleh(client, pasien_account, make_patient) -> None:
    guardian = f"PJ-{uuid.uuid4().hex[:8]}"
    await make_patient(
        nama_lengkap=NAMA_BAYI,
        tanggal_lahir="2026-01-06",
        jenis_kelamin="L",
        nama_penanggung_jawab=guardian,
    )
    res = await client.post(
        "/patients",
        json={
            "nama_lengkap": NAMA_BAYI,
            "tanggal_lahir": "2026-01-06",
            "jenis_kelamin": "L",
            "nama_penanggung_jawab": guardian + "-beda",
        },
        headers=pasien_account["headers"],
    )
    assert res.status_code == 201


# ---------- GET /patients ----------


async def test_list_ringkas_dan_isolasi_akun(client, pasien_account, make_patient) -> None:
    await make_patient()
    await make_patient(nama_lengkap=f"Dewi Kedua {uuid.uuid4().hex[:8]}")
    res = await client.get("/patients", headers=pasien_account["headers"])
    assert res.status_code == 200
    data = res.json()
    assert set(data) == {"items", "total", "limit", "offset"}
    assert data["total"] == 2
    for item in data["items"]:
        assert set(item) == {
            "id", "no_rm", "nama_lengkap", "tanggal_lahir", "jenis_kelamin", "nama_penanggung_jawab"
        }
    # Isolasi: akun lain tidak melihat pasien akun ini
    other = f"o_{uuid.uuid4().hex[:12]}"
    await client.post(
        "/register",
        json={"nama_lengkap": "Orang Lain", "username": other, "password": "rahasia123"},
    )
    token = (await client.post(
        "/login", json={"username": other, "password": "rahasia123"}
    )).json()["access_token"]
    res2 = await client.get("/patients", headers={"Authorization": f"Bearer {token}"})
    assert res2.json()["total"] == 0


async def test_list_bidan_semua_dan_cari(
    client, bidan_token: str, make_patient
) -> None:
    """Bidan melihat semua profil aktif; `q` cari nama/no_rm (bukan wildcard)."""
    nama = f"Ani Cari {uuid.uuid4().hex[:8]}"
    p = await make_patient(nama_lengkap=nama)
    bidan = {"Authorization": f"Bearer {bidan_token}"}

    # Bidan bisa daftar semua (pagination, default 20)
    res = await client.get("/patients", headers=bidan)
    assert res.status_code == 200
    assert res.json()["total"] >= 1

    # Cari sebagian nama (unik per test), tidak peka huruf besar
    q_nama = await client.get(f"/patients?q=ani%20cari%20{nama.split()[-1]}", headers=bidan)
    assert [i["id"] for i in q_nama.json()["items"]] == [p["id"]]

    # Cari via no_rm
    q_rm = await client.get(f"/patients?q={p['no_rm']}", headers=bidan)
    assert q_rm.json()["total"] >= 1
    assert p["id"] in {i["id"] for i in q_rm.json()["items"]}

    # `%` dari user bukan wildcard
    q_persen = await client.get("/patients?q=%25", headers=bidan)
    assert q_persen.json()["total"] == 0

    # Tidak ketemu
    q_kosong = await client.get("/patients?q=tidakada_xyz_999", headers=bidan)
    assert q_kosong.json()["total"] == 0
    assert q_kosong.json()["items"] == []


async def test_list_q_pasien_hanya_miliknya(
    client, pasien_account, make_patient
) -> None:
    nama = f"Siti Cari {uuid.uuid4().hex[:8]}"
    p = await make_patient(nama_lengkap=nama)
    token = nama.split()[-1]
    res = await client.get(f"/patients?q={token}", headers=pasien_account["headers"])
    assert res.status_code == 200
    assert [i["id"] for i in res.json()["items"]] == [p["id"]]


# ---------- GET/PATCH /patients/{id} ----------


async def test_detail_owner_dan_bidan(client, pasien_account, make_patient, bidan_token) -> None:
    p = await make_patient(nik=nik_unik())
    headers_owner = pasien_account["headers"]

    own = await client.get(f"/patients/{p['id']}", headers=headers_owner)
    assert own.status_code == 200
    assert own.json()["no_rm"] == p["no_rm"]

    # Bidan hanya baca: boleh lihat detail
    bidan = await client.get(
        f"/patients/{p['id']}", headers={"Authorization": f"Bearer {bidan_token}"}
    )
    assert bidan.status_code == 200
    assert bidan.json()["id"] == p["id"]


async def test_detail_pasien_lain_404(client, unique_username, make_patient) -> None:
    p = await make_patient()
    other = f"o_{uuid.uuid4().hex[:12]}"
    await client.post(
        "/register",
        json={"nama_lengkap": "Orang Lain", "username": other, "password": "rahasia123"},
    )
    token = (await client.post(
        "/login", json={"username": other, "password": "rahasia123"}
    )).json()["access_token"]
    res = await client.get(
        f"/patients/{p['id']}", headers={"Authorization": f"Bearer {token}"}
    )
    # Kontrak: data milik orang lain sengaja 404 (tidak bisa dicek kepemilikannya)
    assert res.status_code == 404


async def test_detail_id_bukan_uuid_422_bukan_500(client, pasien_account) -> None:
    """Path param id wajib UUID: '1' ditolak 422, bukan 500 INTERNAL_ERROR."""
    res = await client.get("/patients/1", headers=pasien_account["headers"])
    assert res.status_code == 422
    assert res.json()["code"] == "VALIDATION_ERROR"


async def test_patch_id_bukan_uuid_422(client, pasien_account) -> None:
    res = await client.patch(
        "/patients/1",
        json={"alamat": "Coba Ubah"},
        headers=pasien_account["headers"],
    )
    assert res.status_code == 422
    assert res.json()["code"] == "VALIDATION_ERROR"


async def test_detail_uuid_valid_tidak_ada_404(client, pasien_account) -> None:
    """UUID valid tapi pasien tidak ada: 404 (beda dengan 422 id invalid)."""
    res = await client.get(
        f"/patients/{uuid.uuid4()}", headers=pasien_account["headers"]
    )
    assert res.status_code == 404
    assert res.json()["code"] == "NOT_FOUND"


async def test_patch_partial_dan_nik_immutable(client, pasien_account, make_patient) -> None:
    nik = nik_unik()
    p = await make_patient(nik=nik, alamat="Alamat Lama")
    headers = pasien_account["headers"]

    res = await client.patch(
        f"/patients/{p['id']}",
        json={"alamat": "Alamat Baru", "nama_lengkap": "Dewi Revisi"},
        headers=headers,
    )
    assert res.status_code == 200
    body = res.json()
    assert body["alamat"] == "Alamat Baru"
    assert body["nama_lengkap"] == "Dewi Revisi"
    # Field yang tidak dikirim tidak berubah; NIK tidak pernah bisa diubah
    assert body["nik"] == nik
    assert body["nomor_wa"] is None


async def test_patch_bidan_403(client, make_patient, bidan_token) -> None:
    p = await make_patient()
    res = await client.patch(
        f"/patients/{p['id']}",
        json={"alamat": "Coba Ubah"},
        headers={"Authorization": f"Bearer {bidan_token}"},
    )
    assert res.status_code == 403


async def test_patch_pasien_lain_404(client, make_patient, unique_username) -> None:
    p = await make_patient()
    other = f"o_{uuid.uuid4().hex[:12]}"
    await client.post(
        "/register",
        json={"nama_lengkap": "Orang Lain", "username": other, "password": "rahasia123"},
    )
    token = (await client.post(
        "/login", json={"username": other, "password": "rahasia123"}
    )).json()["access_token"]
    res = await client.patch(
        f"/patients/{p['id']}",
        json={"alamat": "Coba Ubah"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert res.status_code == 404


# ---------- Duplikat lewat PATCH (Jira 3.2.1) ----------


async def test_patch_menjadi_duplikat_409(client, pasien_account, make_patient) -> None:
    """PATCH tidak boleh dipakai mengakali aturan duplikat create."""
    guardian = f"PJ-{uuid.uuid4().hex[:8]}"
    nama = f"Kembar {uuid.uuid4().hex[:6]}"
    pertama = await make_patient(
        nama_lengkap=nama,
        tanggal_lahir="2026-02-02",
        jenis_kelamin="L",
        nama_penanggung_jawab=guardian,
    )
    kedua = await make_patient(
        nama_lengkap=f"Lain {uuid.uuid4().hex[:6]}",
        tanggal_lahir="2026-02-03",
        jenis_kelamin="L",
        nama_penanggung_jawab=guardian,
    )

    res = await client.patch(
        f"/patients/{kedua['id']}",
        json={
            "nama_lengkap": nama.upper(),  # beda huruf besar tetap dianggap sama
            "tanggal_lahir": "2026-02-02",
            "nama_penanggung_jawab": guardian,
        },
        headers=pasien_account["headers"],
    )
    assert res.status_code == 409, res.text
    assert res.json()["code"] == "PATIENT_EXISTS"
    assert res.json()["message"] == "Data sudah terdaftar, hubungi klinik"

    # Data pasien kedua tidak berubah setelah penolakan
    cek = await client.get(f"/patients/{kedua['id']}", headers=pasien_account["headers"])
    assert cek.json()["nama_lengkap"] != nama.upper()
    assert cek.json()["tanggal_lahir"] == "2026-02-03"

    # Pasien pertama tetap utuh
    cek1 = await client.get(f"/patients/{pertama['id']}", headers=pasien_account["headers"])
    assert cek1.json()["nama_lengkap"] == nama


async def test_patch_dirinya_sendiri_tidak_dianggap_duplikat(
    client, pasien_account, make_patient
) -> None:
    """Mengirim nilai yang sama dengan dirinya sendiri harus lolos (200)."""
    guardian = f"PJ-{uuid.uuid4().hex[:8]}"
    nama = f"Diri {uuid.uuid4().hex[:6]}"
    p = await make_patient(
        nama_lengkap=nama,
        tanggal_lahir="2026-03-03",
        jenis_kelamin="P",
        nama_penanggung_jawab=guardian,
    )

    # Field identitas sama persis + ubah alamat -> harus 200
    res = await client.patch(
        f"/patients/{p['id']}",
        json={
            "nama_lengkap": nama,
            "tanggal_lahir": "2026-03-03",
            "nama_penanggung_jawab": guardian,
            "alamat": "Jl. Baru No. 1",
        },
        headers=pasien_account["headers"],
    )
    assert res.status_code == 200, res.text
    assert res.json()["alamat"] == "Jl. Baru No. 1"
    assert res.json()["nama_lengkap"] == nama

    # Hanya ubah alamat juga 200
    res2 = await client.patch(
        f"/patients/{p['id']}",
        json={"alamat": "Jl. Baru No. 2"},
        headers=pasien_account["headers"],
    )
    assert res2.status_code == 200
    assert res2.json()["alamat"] == "Jl. Baru No. 2"


async def test_patch_nama_sama_penanggung_jawab_beda_200(
    client, pasien_account, make_patient
) -> None:
    """Kombinasi berbeda (PJ lain) bukan duplikat."""
    nama = f"Bayi {uuid.uuid4().hex[:6]}"
    p = await make_patient(
        nama_lengkap=nama,
        tanggal_lahir="2026-04-04",
        jenis_kelamin="L",
        nama_penanggung_jawab=f"PJ-{uuid.uuid4().hex[:8]}",
    )
    res = await client.patch(
        f"/patients/{p['id']}",
        json={"nama_penanggung_jawab": f"PJ-{uuid.uuid4().hex[:8]}"},
        headers=pasien_account["headers"],
    )
    assert res.status_code == 200, res.text
