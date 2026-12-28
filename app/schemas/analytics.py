"""Skema analitik rule-based (kontrak 8.x)."""

from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict

Segmen = Literal["Bayi", "Anak", "Dewasa"]


class Periode(BaseModel):
    """Periode data; `null` berarti tanpa batas (seluruh riwayat)."""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [{"dari": "2026-11-01", "sampai": "2026-11-30"}]
        }
    )

    dari: date | None
    sampai: date | None


class LayananJumlah(BaseModel):
    """Jumlah kunjungan satu layanan dalam sebuah segmen."""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [{"kode": "IMUNISASI", "nama": "Imunisasi", "jumlah": 329}]
        }
    )

    kode: str
    nama: str
    jumlah: int


class SegmenUsia(BaseModel):
    """Satu segmen usia rule-based (bukan hasil K-Means)."""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "segmen": "Bayi",
                    "jumlah_kunjungan": 403,
                    "persentase": 16.73,
                    "layanan_top3": [
                        {"kode": "IMUNISASI", "nama": "Imunisasi", "jumlah": 329},
                        {"kode": "PIJAT_BAYI", "nama": "Pijat Bayi", "jumlah": 65},
                        {"kode": "BEROBAT", "nama": "Berobat", "jumlah": 9},
                    ],
                }
            ]
        }
    )

    segmen: Segmen
    jumlah_kunjungan: int
    persentase: float
    layanan_top3: list[LayananJumlah]


class SegmenTerbanyak(BaseModel):
    """Segmen dengan kunjungan terbanyak ("Profil Usia Dominan")."""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {"segmen": "Dewasa", "jumlah_kunjungan": 1818, "persentase": 75.47}
            ]
        }
    )

    segmen: Segmen
    jumlah_kunjungan: int
    persentase: float


class ClusteringResponse(BaseModel):
    """Response `GET /analytics/clustering`."""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "periode": {"dari": None, "sampai": None},
                    "total_kunjungan": 2409,
                    "terbanyak": {
                        "segmen": "Dewasa",
                        "jumlah_kunjungan": 1818,
                        "persentase": 75.47,
                    },
                    "segmen": [
                        {
                            "segmen": "Bayi",
                            "jumlah_kunjungan": 403,
                            "persentase": 16.73,
                            "layanan_top3": [
                                {
                                    "kode": "IMUNISASI",
                                    "nama": "Imunisasi",
                                    "jumlah": 329,
                                }
                            ],
                        }
                    ],
                }
            ]
        }
    )

    periode: Periode
    total_kunjungan: int
    terbanyak: SegmenTerbanyak | None
    segmen: list[SegmenUsia]
