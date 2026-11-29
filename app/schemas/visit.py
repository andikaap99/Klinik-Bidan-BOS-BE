"""Skema request/response Registrasi Kunjungan (kontrak 6.1)."""

import uuid
from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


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
