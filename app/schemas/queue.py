"""Skema antrian aktif (kontrak §6.7).

Catatan bentuk: di endpoint ini kunci id kunjungan bernama `visit_id`
(bukan `id` seperti objek Kunjungan), dan item memakai bentuk ringkas khusus
antrean, bukan objek Kunjungan utuh.
"""

import uuid
from datetime import date

from pydantic import BaseModel, ConfigDict

from app.schemas.visit import PatientRef, ServiceRef


class QueueVisit(BaseModel):
    """Satu baris antrean: kunjungan + pasien + layanan + estimasi."""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "visit_id": "9a1b2c3d-0000-0000-0000-000000000009",
                    "queue_number": 3,
                    "patient": {
                        "id": "3f2c9a52-0000-0000-0000-000000000002",
                        "no_rm": "RM-000001",
                        "nama_lengkap": "Siti Aminah",
                    },
                    "service": {"id": 2, "nama": "Imunisasi"},
                    "status": "antre",
                    "keluhan": "Demam ringan",
                    "estimasi_menit": 30,
                }
            ]
        }
    )

    visit_id: uuid.UUID
    queue_number: int
    patient: PatientRef
    service: ServiceRef
    status: str
    keluhan: str | None
    estimasi_menit: int


class QueueBeingExamined(BaseModel):
    """Pasien yang sedang diperiksa (tanpa keluhan & estimasi)."""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "visit_id": "9a1b2c3d-0000-0000-0000-000000000008",
                    "queue_number": 2,
                    "patient": {
                        "id": "3f2c9a52-0000-0000-0000-000000000004",
                        "no_rm": "RM-000004",
                        "nama_lengkap": "Dewi",
                    },
                    "service": {"id": 1, "nama": "Pemeriksaan Ibu Hamil"},
                }
            ]
        }
    )

    visit_id: uuid.UUID
    queue_number: int
    patient: PatientRef
    service: ServiceRef


class QueueResponse(BaseModel):
    """Antrian aktif satu tanggal + sesi (kontrak §6.7)."""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "visit_date": "2026-11-08",
                    "sesi": "pagi_siang",
                    "sedang_diperiksa": {
                        "visit_id": "9a1b2c3d-0000-0000-0000-000000000008",
                        "queue_number": 2,
                        "patient": {
                            "id": "3f2c9a52-0000-0000-0000-000000000004",
                            "no_rm": "RM-000004",
                            "nama_lengkap": "Dewi",
                        },
                        "service": {"id": 1, "nama": "Pemeriksaan Ibu Hamil"},
                    },
                    "items": [
                        {
                            "visit_id": "9a1b2c3d-0000-0000-0000-000000000009",
                            "queue_number": 3,
                            "patient": {
                                "id": "3f2c9a52-0000-0000-0000-000000000002",
                                "no_rm": "RM-000001",
                                "nama_lengkap": "Siti Aminah",
                            },
                            "service": {"id": 2, "nama": "Imunisasi"},
                            "status": "antre",
                            "keluhan": "Demam ringan",
                            "estimasi_menit": 30,
                        }
                    ],
                }
            ]
        }
    )

    visit_date: date
    sesi: str
    sedang_diperiksa: QueueBeingExamined | None
    items: list[QueueVisit]
