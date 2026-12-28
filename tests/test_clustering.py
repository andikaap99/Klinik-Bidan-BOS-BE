"""Tests GET /analytics/clustering (rule-based segmen usia)."""

import uuid
from datetime import date

import pytest

from app.db import get_session_factory
from app.models import Visit

pytestmark = pytest.mark.asyncio

TANGGAL = date(2026, 6, 15)


async def _tambah_kunjungan(
    patient_id: str, service_id: int, queue_number: int, status: str = "selesai"
) -> None:
    """Sisipkan kunjungan lampau langsung ke DB (booking API hanya hari ini+)."""
    async with get_session_factory()() as session:
        async with session.begin():
            session.add(
                Visit(
                    patient_id=uuid.UUID(patient_id),
                    service_id=service_id,
                    visit_date=TANGGAL,
                    sesi="pagi_siang",
                    queue_number=queue_number,
                    status=status,
                )
            )


async def test_segmen_usia_batas_dan_agregasi(
    client, bidan_token, make_patient, service_ids, slot_bersih
) -> None:
    await slot_bersih(TANGGAL)
    # Batas aturan: <12 bln Bayi, 12 bln..<14 th Anak, >=14 th Dewasa
    bayi = await make_patient(tanggal_lahir="2025-06-16")  # 11 bln 30 hr
    anak_12 = await make_patient(tanggal_lahir="2025-06-15")  # tepat 12 bulan
    anak_13 = await make_patient(tanggal_lahir="2012-06-16")  # 13 th 11 bln
    dewasa = await make_patient(tanggal_lahir="2012-06-15")  # tepat 14 tahun

    await _tambah_kunjungan(bayi["id"], service_ids["IMUNISASI"], 1)
    await _tambah_kunjungan(bayi["id"], service_ids["PIJAT_BAYI"], 2)
    await _tambah_kunjungan(anak_12["id"], service_ids["BEROBAT"], 3)
    await _tambah_kunjungan(anak_13["id"], service_ids["BEROBAT"], 4)
    await _tambah_kunjungan(dewasa["id"], service_ids["KB"], 5)
    await _tambah_kunjungan(dewasa["id"], service_ids["IBU_HAMIL"], 6)
    await _tambah_kunjungan(dewasa["id"], service_ids["BEROBAT"], 7)
    # Batal tidak dihitung
    await _tambah_kunjungan(bayi["id"], service_ids["USG"], 8, status="batal")

    res = await client.get(
        f"/analytics/clustering?date_from={TANGGAL}&date_to={TANGGAL}",
        headers={"Authorization": f"Bearer {bidan_token}"},
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert set(body) == {"periode", "total_kunjungan", "terbanyak", "segmen"}
    assert body["periode"] == {"dari": str(TANGGAL), "sampai": str(TANGGAL)}
    assert body["total_kunjungan"] == 7

    segmen = {s["segmen"]: s for s in body["segmen"]}
    assert [s["segmen"] for s in body["segmen"]] == ["Bayi", "Anak", "Dewasa"]
    assert segmen["Bayi"]["jumlah_kunjungan"] == 2
    assert segmen["Anak"]["jumlah_kunjungan"] == 2
    assert segmen["Dewasa"]["jumlah_kunjungan"] == 3
    assert segmen["Bayi"]["persentase"] == 28.57
    assert segmen["Dewasa"]["persentase"] == 42.86

    top_bayi = segmen["Bayi"]["layanan_top3"]
    assert [x["kode"] for x in top_bayi] == ["IMUNISASI", "PIJAT_BAYI"]
    assert all(set(x) == {"kode", "nama", "jumlah"} for x in top_bayi)
    assert [x["jumlah"] for x in segmen["Dewasa"]["layanan_top3"]] == [1, 1, 1]

    assert body["terbanyak"] == {
        "segmen": "Dewasa",
        "jumlah_kunjungan": 3,
        "persentase": 42.86,
    }

    await slot_bersih(TANGGAL)


async def test_default_seluruh_riwayat_dan_filter_kosong(
    client, bidan_token, make_patient, service_ids, slot_bersih
) -> None:
    await slot_bersih(TANGGAL)
    p = await make_patient(tanggal_lahir="1990-01-01")
    await _tambah_kunjungan(p["id"], service_ids["KB"], 1)
    bidan = {"Authorization": f"Bearer {bidan_token}"}

    # Tanpa filter: seluruh riwayat, minimal memuat kunjungan di atas
    semua = await client.get("/analytics/clustering", headers=bidan)
    assert semua.status_code == 200
    assert semua.json()["total_kunjungan"] >= 1
    assert semua.json()["periode"] == {"dari": None, "sampai": None}

    # Rentang tanpa data: semua segmen nol, terbanyak null
    kosong = await client.get(
        "/analytics/clustering?date_from=2020-01-01&date_to=2020-01-02",
        headers=bidan,
    )
    assert kosong.status_code == 200
    body = kosong.json()
    assert body["total_kunjungan"] == 0
    assert body["terbanyak"] is None
    assert [s["jumlah_kunjungan"] for s in body["segmen"]] == [0, 0, 0]
    assert all(s["persentase"] == 0.0 for s in body["segmen"])

    await slot_bersih(TANGGAL)


async def test_akses_dan_validasi(client, pasien_account, bidan_token) -> None:
    assert (await client.get("/analytics/clustering")).status_code == 401

    res = await client.get(
        "/analytics/clustering", headers=pasien_account["headers"]
    )
    assert res.status_code == 403
    assert res.json()["code"] == "FORBIDDEN"

    bad = await client.get(
        "/analytics/clustering?date_from=bukan-tanggal",
        headers={"Authorization": f"Bearer {bidan_token}"},
    )
    assert bad.status_code == 422
    assert bad.json()["code"] == "VALIDATION_ERROR"
