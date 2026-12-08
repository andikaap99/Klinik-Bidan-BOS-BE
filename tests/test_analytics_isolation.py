"""Penjaga pemisahan data identitas vs data analitik (Jira 3.2.1).

Prinsip: data pasien yang bisa diidentifikasi (nama, NIK, alamat, nomor WA)
tidak boleh dipakai sebagai bahan analitik/agregat. View analitik hanya boleh
berisi id & agregat numerik.

Test ini memeriksa skema view langsung di database, sehingga tetap berlaku
walau view diubah lewat migrasi baru.
"""

import pytest

pytestmark = pytest.mark.asyncio

# Kolom yang tidak boleh muncul di view analitik/antrean
KOLOM_IDENTITAS = {
    "nama_lengkap",
    "nik",
    "alamat",
    "nomor_wa",
    "nama_penanggung_jawab",
    "tanggal_lahir",
    "jenis_kelamin",
}

VIEW_ANALITIK = ("v_daily_visits", "v_queue_estimation", "v_latest_forecast")


async def test_view_analitik_tanpa_kolom_identitas() -> None:
    from sqlalchemy import text

    from app.db import get_session_factory

    async with get_session_factory()() as session:
        for view in VIEW_ANALITIK:
            kolom = (
                await session.execute(
                    text(
                        """
                        SELECT column_name
                        FROM information_schema.columns
                        WHERE table_schema = 'public' AND table_name = :v
                        """
                    ).bindparams(v=view)
                )
            ).scalars().all()
            assert kolom, f"view {view} tidak ditemukan"
            bocor = set(kolom) & KOLOM_IDENTITAS
            assert not bocor, f"view {view} membocorkan kolom identitas: {sorted(bocor)}"


async def test_response_pasien_tanpa_field_internal(
    client, pasien_account, make_patient
) -> None:
    """Response profil tidak boleh memuat user_id / deleted_at / merged_into_id."""
    p = await make_patient()
    field_terlarang = {"user_id", "deleted_at", "merged_into_id"}

    detail = await client.get(f"/patients/{p['id']}", headers=pasien_account["headers"])
    assert not (set(detail.json()) & field_terlarang)

    daftar = await client.get("/patients", headers=pasien_account["headers"])
    for item in daftar.json()["items"]:
        assert not (set(item) & field_terlarang)
        # Item ringkas memang tidak membawa NIK/alamat/WA
        assert not (set(item) & {"nik", "alamat", "nomor_wa"})


async def test_estimasi_hanya_agregat_tanpa_identitas(
    client, pasien_account, make_patient, make_visit, service_ids, slot_bersih
) -> None:
    """Endpoint estimasi (turunan view antrean) tidak mengirim identitas pasien."""
    from datetime import date, timedelta

    d = date.today() + timedelta(days=6)
    await slot_bersih(d)
    p1 = await make_patient()
    p2 = await make_patient()
    await make_visit(p1["id"], service_ids["IBU_HAMIL"], d.isoformat(), sesi="sore_malam")
    _, booked = await make_visit(p2["id"], service_ids["KB"], d.isoformat(), sesi="sore_malam")

    res = await client.get(
        f"/estimation?visit_id={booked['id']}", headers=pasien_account["headers"]
    )
    assert res.status_code == 200
    body = res.json()
    assert not (set(body) & KOLOM_IDENTITAS)
    assert set(body) == {
        "visit_id",
        "queue_number",
        "sesi",
        "status",
        "antrean_di_depan",
        "estimasi_menit",
        "perkiraan_dipanggil",
    }

    await slot_bersih(d)
