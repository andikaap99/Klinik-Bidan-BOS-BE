"""Skema request/response Registrasi Kunjungan (kontrak 6.1)."""

import uuid
from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.common import LocalDatetime


class VisitCreate(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "patient_id": "3f2c9a52-0000-0000-0000-000000000002",
                    "service_id": 1,
                    "visit_date": "2026-11-08",
                    "sesi": "pagi_siang",
                    "keluhan": "Kontrol kehamilan",
                }
            ]
        }
    )

    patient_id: uuid.UUID
    service_id: int
    visit_date: date
    sesi: Literal["pagi_siang", "sore_malam"]
    keluhan: str | None = Field(default=None, max_length=1000)


class WalkInCreate(BaseModel):
    """Pendaftaran darurat persalinan oleh bidan (kontrak 6.8)."""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "patient_id": "3f2c9a52-0000-0000-0000-000000000002",
                    "keluhan": "Mau bersalin",
                }
            ]
        }
    )

    patient_id: uuid.UUID
    keluhan: str | None = Field(default=None, max_length=1000)


class ServiceRef(BaseModel):
    model_config = ConfigDict(
        from_attributes=True,
        json_schema_extra={
            "examples": [{"id": 1, "nama": "Pemeriksaan Ibu Hamil"}]
        },
    )

    id: int
    nama: str


class VisitCreated(BaseModel):
    """Response 201 booking — bentuk persis sesuai kontrak 6.1."""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "id": "9a1b2c3d-0000-0000-0000-000000000009",
                    "patient_id": "3f2c9a52-0000-0000-0000-000000000002",
                    "service": {"id": 1, "nama": "Pemeriksaan Ibu Hamil"},
                    "visit_date": "2026-11-08",
                    "sesi": "pagi_siang",
                    "queue_number": 3,
                    "status": "antre",
                }
            ]
        }
    )

    id: uuid.UUID
    patient_id: uuid.UUID
    service: ServiceRef
    visit_date: date
    sesi: str
    queue_number: int
    status: str


class PatientRef(BaseModel):
    """Pasien ringkas di dalam objek kunjungan (kontrak §2)."""

    model_config = ConfigDict(
        from_attributes=True,
        json_schema_extra={
            "examples": [
                {
                    "id": "3f2c9a52-0000-0000-0000-000000000002",
                    "no_rm": "RM-000001",
                    "nama_lengkap": "Siti Aminah",
                }
            ]
        },
    )

    id: uuid.UUID
    no_rm: str
    nama_lengkap: str


class VisitDetail(BaseModel):
    """Kunjungan detail (kontrak §2/§6.3): ringkas + keluhan & timestamp."""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "id": "9a1b2c3d-0000-0000-0000-000000000009",
                    "patient": {
                        "id": "3f2c9a52-0000-0000-0000-000000000002",
                        "no_rm": "RM-000001",
                        "nama_lengkap": "Siti Aminah",
                    },
                    "service": {"id": 1, "nama": "Pemeriksaan Ibu Hamil"},
                    "visit_date": "2026-11-08",
                    "sesi": "pagi_siang",
                    "queue_number": 3,
                    "status": "batal",
                    "keluhan": "Mual berlebihan",
                    "registered_at": "2026-11-07T20:10:00+07:00",
                    "started_at": None,
                    "finished_at": None,
                }
            ]
        }
    )

    id: uuid.UUID
    patient: PatientRef
    service: ServiceRef
    visit_date: date
    sesi: str
    queue_number: int
    status: str
    keluhan: str | None
    registered_at: LocalDatetime
    started_at: LocalDatetime | None
    finished_at: LocalDatetime | None


class VisitEstimation(BaseModel):
    """Estimasi waktu tunggu (kontrak §6.4).

    `estimasi_menit` = jumlah durasi layanan antrean di depan (status
    `antre`/`diperiksa`, tanggal + sesi sama). `perkiraan_dipanggil` =
    `max(sekarang, awal sesi) + estimasi_menit` — booking sebelum klinik buka
    dijawab dengan jam buka sesi (09:00 pagi, 17:00 sore), bukan jam daftar.
    """

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "visit_id": "9a1b2c3d-0000-0000-0000-000000000009",
                    "queue_number": 3,
                    "sesi": "pagi_siang",
                    "status": "antre",
                    "antrean_di_depan": 2,
                    "estimasi_menit": 75,
                    "perkiraan_dipanggil": "2026-11-08T10:15:00+07:00",
                }
            ]
        }
    )

    visit_id: uuid.UUID
    queue_number: int
    sesi: str
    status: str
    antrean_di_depan: int
    estimasi_menit: int
    perkiraan_dipanggil: LocalDatetime


class VisitItem(BaseModel):
    """Kunjungan ringkas untuk daftar (kontrak §2/§6.2)."""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "id": "9a1b2c3d-0000-0000-0000-000000000009",
                    "patient": {
                        "id": "3f2c9a52-0000-0000-0000-000000000002",
                        "no_rm": "RM-000001",
                        "nama_lengkap": "Siti Aminah",
                    },
                    "service": {"id": 1, "nama": "Pemeriksaan Ibu Hamil"},
                    "visit_date": "2026-11-08",
                    "sesi": "pagi_siang",
                    "queue_number": 3,
                    "status": "antre",
                }
            ]
        }
    )

    id: uuid.UUID
    patient: PatientRef
    service: ServiceRef
    visit_date: date
    sesi: str
    queue_number: int
    status: str


class VisitListResponse(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "items": [
                        {
                            "id": "9a1b2c3d-0000-0000-0000-000000000009",
                            "patient": {
                                "id": "3f2c9a52-0000-0000-0000-000000000002",
                                "no_rm": "RM-000001",
                                "nama_lengkap": "Siti Aminah",
                            },
                            "service": {"id": 1, "nama": "Pemeriksaan Ibu Hamil"},
                            "visit_date": "2026-11-08",
                            "sesi": "pagi_siang",
                            "queue_number": 3,
                            "status": "antre",
                        }
                    ],
                    "total": 1,
                    "limit": 20,
                    "offset": 0,
                }
            ]
        }
    )

    items: list[VisitItem]
    total: int
    limit: int
    offset: int


class VisitStatusUpdate(BaseModel):
    """PATCH /visits/{id}/status — hanya dua target yang sah (kontrak §6.6)."""

    model_config = ConfigDict(
        json_schema_extra={"examples": [{"status": "diperiksa"}]}
    )

    status: Literal["diperiksa", "selesai"]
