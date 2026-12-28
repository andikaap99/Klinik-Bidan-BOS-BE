"""Skema response Prediksi kedatangan 7 hari (kontrak 8.1)."""

from datetime import date

from pydantic import BaseModel, ConfigDict

from app.schemas.common import LocalDatetime


class PrediksiLayanan(BaseModel):
    """Prediksi satu layanan pada satu tanggal."""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "service_id": 1,
                    "kode": "IBU_HAMIL",
                    "nama": "Pemeriksaan Ibu Hamil",
                    "predicted_count": 6.2,
                }
            ]
        }
    )

    service_id: int
    kode: str
    nama: str
    predicted_count: float


class PrediksiHari(BaseModel):
    """Prediksi satu tanggal target: total + rincian per layanan."""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "target_date": "2026-12-28",
                    "total": 9.3,
                    "layanan": [
                        {
                            "service_id": 1,
                            "kode": "IBU_HAMIL",
                            "nama": "Pemeriksaan Ibu Hamil",
                            "predicted_count": 6.2,
                        },
                        {
                            "service_id": 2,
                            "kode": "IMUNISASI",
                            "nama": "Imunisasi",
                            "predicted_count": 3.1,
                        },
                    ],
                }
            ]
        }
    )

    target_date: date
    total: float
    layanan: list[PrediksiLayanan]


class PrediksiResponse(BaseModel):
    """Response `GET /predict` (kontrak §8.1)."""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "generated_at": "2026-12-28T02:00:00+07:00",
                    "data": [
                        {
                            "target_date": "2026-12-28",
                            "total": 9.3,
                            "layanan": [
                                {
                                    "service_id": 1,
                                    "kode": "IBU_HAMIL",
                                    "nama": "Pemeriksaan Ibu Hamil",
                                    "predicted_count": 6.2,
                                },
                                {
                                    "service_id": 2,
                                    "kode": "IMUNISASI",
                                    "nama": "Imunisasi",
                                    "predicted_count": 3.1,
                                },
                            ],
                        }
                    ],
                }
            ]
        }
    )

    generated_at: LocalDatetime | None
    data: list[PrediksiHari]
