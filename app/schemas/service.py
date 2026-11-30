"""Skema response daftar layanan (kontrak bagian 5)."""

from pydantic import BaseModel, ConfigDict


class ServiceOut(BaseModel):
    """Bentuk ringkas untuk semua role (pasien tidak melihat durasi)."""

    model_config = ConfigDict(
        from_attributes=True,
        json_schema_extra={
            "examples": [
                {"id": 1, "kode": "IBU_HAMIL", "nama": "Pemeriksaan Ibu Hamil"}
            ]
        },
    )

    id: int
    kode: str
    nama: str


class ServiceOutBidan(ServiceOut):
    """Untuk bidan: ditambah durasi estimasi (0 = belum ditentukan)."""

    model_config = ConfigDict(
        from_attributes=True,
        json_schema_extra={
            "examples": [
                {
                    "id": 1,
                    "kode": "IBU_HAMIL",
                    "nama": "Pemeriksaan Ibu Hamil",
                    "avg_duration_minutes": 60,
                }
            ]
        },
    )

    avg_duration_minutes: int


class ServiceListResponse(BaseModel):
    """Pagination sesuai ketentuan umum: limit default 20, maksimal 100."""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "items": [
                        {"id": 1, "kode": "IBU_HAMIL", "nama": "Pemeriksaan Ibu Hamil"},
                        {"id": 3, "kode": "IMUNISASI", "nama": "Imunisasi"},
                    ],
                    "total": 8,
                    "limit": 20,
                    "offset": 0,
                }
            ]
        }
    )

    items: list[ServiceOutBidan | ServiceOut]
    total: int
    limit: int
    offset: int
