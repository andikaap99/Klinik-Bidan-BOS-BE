"""Skema rekam medis SOAP (kontrak §7).

`objective` dan `service_details` adalah objek JSON bebas (key-value apa pun),
karena tiap layanan mencatat data berbeda. Frontend cukup menampilkan
pasangan key-value tanpa perlu tahu daftar field-nya.
"""

import uuid
from datetime import date
from typing import Annotated, Any

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
)

from app.schemas.common import LocalDatetime


class MedicalRecordCreate(BaseModel):
    """Request `POST /visits/{id}/medical_record` — semua field opsional."""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "subjective": "Mual sejak 3 hari",
                    "objective": {"tekanan_darah": "110/70", "berat_badan": 58, "djj": 140},
                    "assessment": "Hamil 12 minggu, emesis gravidarum",
                    "plan": "Edukasi nutrisi, vitamin B6",
                    "service_details": {
                        "hpht": "2026-08-01",
                        "usia_kehamilan_minggu": 12,
                    },
                    "patient_note": "Perbanyak minum dan istirahat",
                    "next_control_date": "2026-11-20",
                    "is_recurring": False,
                    "obat": ["Lecozine", "PP"],
                }
            ]
        }
    )

    subjective: str | None = Field(default=None, max_length=5000)
    objective: dict[str, Any] = Field(
        default_factory=dict,
        description="Objek JSON bebas (mis. tekanan_darah, berat_badan, djj)",
    )
    assessment: str | None = Field(default=None, max_length=5000)
    plan: str | None = Field(default=None, max_length=5000)
    service_details: dict[str, Any] = Field(
        default_factory=dict,
        description="Objek JSON bebas khusus layanan (mis. hpht, usia_kehamilan_minggu)",
    )
    patient_note: str | None = Field(default=None, max_length=5000)
    next_control_date: date | None = None
    is_recurring: bool = Field(
        default=False,
        description=(
            "Pasien berulang (jadwal kontrol). Bila true: next_control_date wajib "
            "dan layanan harus KB atau Imunisasi."
        ),
    )
    obat: list[
        Annotated[str, StringConstraints(strip_whitespace=True, max_length=100)]
    ] = Field(
        default_factory=list,
        max_length=50,
        description=(
            "Nama obat yang diketik bidan. Duplikat (tanpa beda huruf besar/kecil) "
            "dan string kosong dibuang server."
        ),
    )

    @field_validator("obat")
    @classmethod
    def _buang_duplikat(cls, nilai: list[str]) -> list[str]:
        """Trim sudah dilakukan StringConstraints; sisakan ejaan pertama."""
        hasil: list[str] = []
        terlihat: set[str] = set()
        for nama in nilai:
            kunci = nama.lower()
            if not kunci or kunci in terlihat:
                continue
            terlihat.add(kunci)
            hasil.append(nama)
        return hasil


class MedicalRecordOutBidan(BaseModel):
    """Tampilan penuh untuk bidan (kontrak §7.2)."""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "visit_id": "9a1b2c3d-0000-0000-0000-000000000009",
                    "subjective": "Mual sejak 3 hari",
                    "objective": {"tekanan_darah": "110/70", "berat_badan": 58, "djj": 140},
                    "assessment": "Hamil 12 minggu, emesis gravidarum",
                    "plan": "Edukasi nutrisi, vitamin B6",
                    "service_details": {
                        "hpht": "2026-08-01",
                        "usia_kehamilan_minggu": 12,
                    },
                    "patient_note": "Perbanyak minum dan istirahat",
                    "next_control_date": "2026-11-20",
                    "is_recurring": True,
                    "obat": ["Lecozine", "PP"],
                    "examined_by": "3f2c9a52-0000-0000-0000-000000000001",
                    "created_at": "2026-10-20T10:30:00+07:00",
                }
            ]
        }
    )

    visit_id: uuid.UUID
    subjective: str | None
    objective: dict[str, Any]
    assessment: str | None
    plan: str | None
    service_details: dict[str, Any]
    patient_note: str | None
    next_control_date: date | None
    is_recurring: bool
    obat: list[str]
    examined_by: uuid.UUID | None
    created_at: LocalDatetime


class MedicalRecordOutPasien(BaseModel):
    """Tampilan terbatas untuk pasien pemilik (kontrak §7.2): hanya 2 field."""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "visit_id": "9a1b2c3d-0000-0000-0000-000000000009",
                    "patient_note": "Perbanyak minum dan istirahat",
                    "next_control_date": "2026-11-20",
                }
            ]
        }
    )

    visit_id: uuid.UUID
    patient_note: str | None
    next_control_date: date | None

class HistoryRecordItem(BaseModel):
    """Satu baris riwayat: rekam medis + info kunjungan (kontrak §7.1)."""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "visit_id": "9a1b2c3d-0000-0000-0000-000000000009",
                    "visit_date": "2026-10-20",
                    "service": {"id": 1, "nama": "Pemeriksaan Ibu Hamil"},
                    "keluhan": "Mual berlebihan",
                    "patient_note": "Perbanyak minum dan istirahat",
                    "next_control_date": "2026-11-20",
                }
            ]
        }
    )

    visit_id: uuid.UUID
    visit_date: date
    service: dict
    keluhan: str | None
    patient_note: str | None
    next_control_date: date | None


class HistoryPatientGroup(BaseModel):
    """Riwayat satu pasien (dikelompokkan per pasien)."""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "patient": {
                        "id": "3f2c9a52-0000-0000-0000-000000000002",
                        "no_rm": "RM-000001",
                        "nama_lengkap": "Siti Aminah",
                    },
                    "records": [
                        {
                            "visit_id": "9a1b2c3d-0000-0000-0000-000000000009",
                            "visit_date": "2026-10-20",
                            "service": {"id": 1, "nama": "Pemeriksaan Ibu Hamil"},
                            "keluhan": "Mual berlebihan",
                            "patient_note": "Perbanyak minum dan istirahat",
                            "next_control_date": "2026-11-20",
                        }
                    ],
                }
            ]
        }
    )

    patient: dict
    records: list[HistoryRecordItem]


class HistoryResponse(BaseModel):
    """Response `GET /medical_record` (kontrak §7.1)."""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "items": [
                        {
                            "patient": {
                                "id": "3f2c9a52-0000-0000-0000-000000000002",
                                "no_rm": "RM-000001",
                                "nama_lengkap": "Siti Aminah",
                            },
                            "records": [
                                {
                                    "visit_id": "9a1b2c3d-0000-0000-0000-000000000009",
                                    "visit_date": "2026-10-20",
                                    "service": {
                                        "id": 1,
                                        "nama": "Pemeriksaan Ibu Hamil",
                                    },
                                    "keluhan": "Mual berlebihan",
                                    "patient_note": "Perbanyak minum dan istirahat",
                                    "next_control_date": "2026-11-20",
                                }
                            ],
                        }
                    ],
                    "total": 1,
                    "limit": 20,
                    "offset": 0,
                }
            ]
        }
    )

    items: list[HistoryPatientGroup]
    total: int
    limit: int
    offset: int
