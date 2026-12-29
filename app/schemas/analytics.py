"""Skema analitik rule-based (kontrak 8.x)."""

import uuid
from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.common import LocalDatetime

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


class MonthlyVisit(BaseModel):
    """Jumlah kunjungan satu bulan + rentang normal statistik."""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "month": 1,
                    "label": "Jan",
                    "visits": 5,
                    "normal_min": 3.0,
                    "normal_max": 6.5,
                }
            ]
        }
    )

    month: int
    label: str
    visits: int
    normal_min: float
    normal_max: float


class WeekdayAverage(BaseModel):
    """Rata-rata kunjungan per hari dalam seminggu (ISO: 1=Senin, 7=Minggu)."""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "weekday": 1,
                    "label": "Sen",
                    "label_en": "Mon",
                    "average_visits": 3.2,
                }
            ]
        }
    )

    weekday: int
    label: str
    label_en: str
    average_visits: float


class PoissonPoint(BaseModel):
    """Satu titik PMF Poisson."""

    model_config = ConfigDict(
        json_schema_extra={"examples": [{"k": 0, "probability": 0.033373}]}
    )

    k: int
    probability: float


class DailyPoisson(BaseModel):
    """Sebaran harian + kurva Poisson teoretis."""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "average_per_day": 3.4,
                    "unit": "pasien/hari",
                    "by_weekday": [
                        {
                            "weekday": 2,
                            "label": "Sel",
                            "label_en": "Tue",
                            "average_visits": 3.8,
                        }
                    ],
                    "poisson_pmf": [{"k": 0, "probability": 0.033373}],
                }
            ]
        }
    )

    average_per_day: float
    unit: str
    by_weekday: list[WeekdayAverage]
    poisson_pmf: list[PoissonPoint]


class PatientVisitDistribution(BaseModel):
    """Response `GET /patient-visit-distribution`."""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "year": 2026,
                    "timezone": "Asia/Jakarta",
                    "monthly": [
                        {
                            "month": 1,
                            "label": "Jan",
                            "visits": 5,
                            "normal_min": 3.0,
                            "normal_max": 6.5,
                        }
                    ],
                    "daily_poisson": {
                        "average_per_day": 3.4,
                        "unit": "pasien/hari",
                        "by_weekday": [
                            {
                                "weekday": 1,
                                "label": "Sen",
                                "label_en": "Mon",
                                "average_visits": 3.2,
                            }
                        ],
                        "poisson_pmf": [{"k": 0, "probability": 0.033373}],
                    },
                }
            ]
        }
    )

    year: int
    timezone: str
    monthly: list[MonthlyVisit]
    daily_poisson: DailyPoisson


class PasienRingkas(BaseModel):
    """Identitas minimal pasien pada daftar jadwal."""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "id": "3f2c9a52-0000-0000-0000-000000000002",
                    "no_rm": "RM-000001",
                    "nama_lengkap": "Siti Aminah",
                }
            ]
        }
    )

    id: uuid.UUID
    no_rm: str
    nama_lengkap: str


class LayananRingkas(BaseModel):
    """Identitas minimal layanan (termasuk kode untuk penanda berulang)."""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [{"id": 4, "kode": "KB", "nama": "Pelayanan KB"}]
        }
    )

    id: int
    kode: str
    nama: str


class ScheduledPatientItem(BaseModel):
    """Satu pasien yang jatuh tempo pada minggu terpilih."""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "patient": {
                        "id": "3f2c9a52-0000-0000-0000-000000000002",
                        "no_rm": "RM-000001",
                        "nama_lengkap": "Siti Aminah",
                    },
                    "service": {"id": 4, "kode": "KB", "nama": "Pelayanan KB"},
                    "next_control_date": "2026-12-31",
                    "hari_lagi": 2,
                }
            ]
        }
    )

    patient: PasienRingkas
    service: LayananRingkas
    next_control_date: date
    hari_lagi: int


class ScheduledPatientsResponse(BaseModel):
    """Response `GET /analytics/scheduled-patients`."""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "week_start": "2026-12-28",
                    "week_end": "2027-01-03",
                    "total": 1,
                    "items": [
                        {
                            "patient": {
                                "id": "3f2c9a52-0000-0000-0000-000000000002",
                                "no_rm": "RM-000001",
                                "nama_lengkap": "Siti Aminah",
                            },
                            "service": {
                                "id": 4,
                                "kode": "KB",
                                "nama": "Pelayanan KB",
                            },
                            "next_control_date": "2026-12-31",
                            "hari_lagi": 2,
                        }
                    ],
                }
            ]
        }
    )

    week_start: date
    week_end: date
    total: int
    items: list[ScheduledPatientItem]


class MedicineUsageItem(BaseModel):
    """Satu obat pada peringkat pemakaian."""

    model_config = ConfigDict(
        json_schema_extra={"examples": [{"nama": "Lecozine", "jumlah": 5}]}
    )

    nama: str
    jumlah: int


class MedicineUsageResponse(BaseModel):
    """Response `GET /analytics/medicines`."""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "items": [
                        {"nama": "Lecozine", "jumlah": 5},
                        {"nama": "PP", "jumlah": 3},
                    ]
                }
            ]
        }
    )

    items: list[MedicineUsageItem]


class SummaryResponse(BaseModel):
    """Response `GET /analytics/summary` (angka periode, bukan LLM)."""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "periode": {"dari": "2026-10-08", "sampai": "2026-11-07"},
                    "total_kunjungan": 120,
                    "selesai": 100,
                    "batal": 10,
                    "pasien_unik": 80,
                    "pasien_baru": 15,
                    "rata_kunjungan_per_hari": 4.0,
                }
            ]
        }
    )

    periode: Periode
    total_kunjungan: int
    selesai: int
    batal: int
    pasien_unik: int
    pasien_baru: int
    rata_kunjungan_per_hari: float


class TrendPoint(BaseModel):
    """Satu titik tren; `tanggal` = awal bucket (hari/Senin/awal bulan)."""

    model_config = ConfigDict(
        json_schema_extra={"examples": [{"tanggal": "2026-11-01", "total": 5}]}
    )

    tanggal: date
    total: int


class TrendResponse(BaseModel):
    """Response `GET /analytics/trend`."""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "interval": "day",
                    "points": [
                        {"tanggal": "2026-11-01", "total": 5},
                        {"tanggal": "2026-11-02", "total": 0},
                    ],
                }
            ]
        }
    )

    interval: Literal["day", "week", "month"]
    points: list[TrendPoint]


class BreakdownLayanan(BaseModel):
    """Jumlah kunjungan satu layanan pada periode sebaran."""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [{"service_id": 1, "nama": "Pemeriksaan Ibu Hamil", "total": 40}]
        }
    )

    service_id: int
    nama: str
    total: int


class BreakdownSesi(BaseModel):
    """Jumlah kunjungan per sesi (kedua sesi selalu muncul)."""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [{"sesi": "pagi_siang", "total": 70}]
        }
    )

    sesi: Literal["pagi_siang", "sore_malam"]
    total: int


class BreakdownHari(BaseModel):
    """Jumlah kunjungan per hari dalam seminggu (selalu 7 baris, Senin dulu)."""

    model_config = ConfigDict(
        json_schema_extra={"examples": [{"hari": "senin", "total": 20}]}
    )

    hari: Literal[
        "senin", "selasa", "rabu", "kamis", "jumat", "sabtu", "minggu"
    ]
    total: int


class BreakdownResponse(BaseModel):
    """Response `GET /analytics/breakdown`."""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "per_layanan": [
                        {"service_id": 1, "nama": "Pemeriksaan Ibu Hamil", "total": 40}
                    ],
                    "per_sesi": [
                        {"sesi": "pagi_siang", "total": 70},
                        {"sesi": "sore_malam", "total": 50},
                    ],
                    "per_hari_minggu": [{"hari": "senin", "total": 20}],
                }
            ]
        }
    )

    per_layanan: list[BreakdownLayanan]
    per_sesi: list[BreakdownSesi]
    per_hari_minggu: list[BreakdownHari]


class InsightResponse(BaseModel):
    """Response `GET /analytics/insight/prediksi` atau `/profil`."""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "generated_at": "2026-12-28T00:00:00+07:00",
                    "sumber": "llm",
                    "periode": {"dari": "2026-01-01", "sampai": "2026-12-28"},
                    "ringkasan_prediksi_jatuh_tempo": [
                        "Proyeksi total kunjungan 7 hari ke depan: 21 kunjungan."
                    ],
                    "ringkasan_distribusi_statistik": [
                        "Rata-rata kunjungan harian 0,02 pasien/hari (tahun 2026)."
                    ],
                }
            ]
        }
    )

    generated_at: LocalDatetime | None
    sumber: Literal["llm", "fallback"] | None
    periode: Periode
    ringkasan_prediksi_jatuh_tempo: list[str] = Field(default_factory=list)
    ringkasan_distribusi_statistik: list[str] = Field(default_factory=list)


class InsightProfilResponse(BaseModel):
    """Response `GET /analytics/insight/profil`."""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "generated_at": "2026-12-28T00:00:00+07:00",
                    "sumber": "fallback",
                    "periode": {"dari": "2026-01-01", "sampai": "2026-12-28"},
                    "ringkasan_profil_obat": [
                        "Segmen usia dominan: Dewasa (5 kunjungan, 71.43%)."
                    ],
                }
            ]
        }
    )

    generated_at: LocalDatetime | None
    sumber: Literal["llm", "fallback"] | None
    periode: Periode
    ringkasan_profil_obat: list[str] = Field(default_factory=list)
