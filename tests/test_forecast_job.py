"""Unit test helper job forecast (tanpa dependency ML terpasang)."""

import json
from datetime import date, datetime
from pathlib import Path

from app.jobs import forecast as job

_MANIFEST = Path(__file__).resolve().parents[1] / "ml/forecasting/model/challenger/manifest.json"


def test_konstanta_layanan_sesuai_manifest_model() -> None:
    manifest = json.loads(_MANIFEST.read_text(encoding="utf-8"))
    assert list(job.KODE_KE_LAYANAN.values()) == manifest["layanan_urutan"]
    assert set(job.LAYANAN_KE_KODE) == set(manifest["layanan_urutan"])
    assert len(manifest["model"]) == 56
    for item in manifest["model"]:
        assert (_MANIFEST.parent / item["file"]).is_file()


def test_build_input_rows_grid_lengkap_30x8_isi_nol() -> None:
    origin = date(2026, 11, 30)
    rows = job.build_input_rows(origin, {(origin, "IBU_HAMIL"): 4})
    assert len(rows) == job.WINDOW_DAYS * 8 == 240

    tanggal = sorted({r["tanggal"] for r in rows})
    assert len(tanggal) == 30
    assert tanggal[0] == "2026-11-01"
    assert tanggal[-1] == "2026-11-30"
    assert {r["layanan"] for r in rows} == set(job.LAYANAN_KE_KODE)

    isi = {(r["tanggal"], r["layanan"]): r["kunjungan"] for r in rows}
    assert isi[("2026-11-30", "Ibu hamil")] == 4
    assert isi[("2026-11-30", "KB")] == 0
    assert sum(r["kunjungan"] for r in rows) == 4


def test_rows_to_insert_buang_total_mapping_dan_bulatkan() -> None:
    service_ids = {kode: i + 1 for i, kode in enumerate(job.KODE_KE_LAYANAN)}
    output = [
        {"tanggal_ramalan": "2026-12-01", "layanan": "Ibu hamil", "prediksi": 6.1234},
        {"tanggal_ramalan": "2026-12-01", "layanan": "KB", "prediksi": -0.2},
        {"tanggal_ramalan": "2026-12-01", "layanan": "TOTAL", "prediksi": 99.0},
        {"tanggal_ramalan": datetime(2026, 12, 2), "layanan": "Imunisasi", "prediksi": 0.0},
        {"tanggal_ramalan": date(2026, 12, 2), "layanan": "USG", "prediksi": 2},
    ]
    rows = job.rows_to_insert(output, service_ids)
    assert rows == [
        (date(2026, 12, 1), service_ids["IBU_HAMIL"], 6.12),
        (date(2026, 12, 1), service_ids["KB"], 0.0),
        (date(2026, 12, 2), service_ids["IMUNISASI"], 0.0),
        (date(2026, 12, 2), service_ids["USG"], 2.0),
    ]
