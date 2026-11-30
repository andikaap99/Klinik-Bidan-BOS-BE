"""Router Layanan (kontrak bagian 5): GET /services, read-only.

Tambah/ubah layanan tidak tersedia (kontrak) — master di-seed via migrasi.
"""

from fastapi import APIRouter, Query
from sqlalchemy import func, select

from app.core.security import CurrentUser
from app.db import SessionDep
from app.models import Service
from app.schemas.common import UNAUTHORIZED, VALIDATION
from app.schemas.service import ServiceListResponse, ServiceOut, ServiceOutBidan

router = APIRouter(tags=["layanan"])

# Role yang melihat durasi (kontrak: bidan). Admin ikut bila sudah aktif.
_DURATION_ROLES = {"bidan", "admin"}


@router.get(
    "/services",
    response_model=ServiceListResponse,
    summary="Daftar layanan klinik",
    responses={
        200: {
            "description": (
                "Bentuk item tergantung role: pasien hanya `id, kode, nama`; "
                "bidan/admin mendapat tambahan `avg_duration_minutes`."
            ),
            "content": {
                "application/json": {
                    "examples": {
                        "pasien": {
                            "summary": "Response untuk pasien (tanpa durasi)",
                            "value": {
                                "items": [
                                    {
                                        "id": 1,
                                        "kode": "IBU_HAMIL",
                                        "nama": "Pemeriksaan Ibu Hamil",
                                    },
                                    {
                                        "id": 3,
                                        "kode": "IMUNISASI",
                                        "nama": "Imunisasi",
                                    },
                                ],
                                "total": 8,
                                "limit": 20,
                                "offset": 0,
                            },
                        },
                        "bidan": {
                            "summary": "Response untuk bidan/admin (dengan durasi)",
                            "value": {
                                "items": [
                                    {
                                        "id": 1,
                                        "kode": "IBU_HAMIL",
                                        "nama": "Pemeriksaan Ibu Hamil",
                                        "avg_duration_minutes": 60,
                                    },
                                    {
                                        "id": 3,
                                        "kode": "IMUNISASI",
                                        "nama": "Imunisasi",
                                        "avg_duration_minutes": 15,
                                    },
                                ],
                                "total": 8,
                                "limit": 20,
                                "offset": 0,
                            },
                        },
                    }
                }
            },
        },
        401: UNAUTHORIZED,
        422: VALIDATION,
    },
)
async def list_services(
    session: SessionDep,
    user: CurrentUser,
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> ServiceListResponse:
    """Semua yang login.

    - **Pasien**: item `{id, kode, nama}` — durasi layanan tidak dibuka.
    - **Bidan/admin**: item `{id, kode, nama, avg_duration_minutes}` untuk
      estimasi antrean. Nilai 0 berarti durasi belum ditentukan (mis. Ibu
      Bersalin).
    """
    total = await session.scalar(select(func.count()).select_from(Service))
    services = (
        await session.scalars(select(Service).order_by(Service.id).limit(limit).offset(offset))
    ).all()

    items: list[ServiceOutBidan | ServiceOut] = []
    if user.role in _DURATION_ROLES:
        items = [ServiceOutBidan.model_validate(s) for s in services]
    else:
        items = [ServiceOut.model_validate(s) for s in services]

    return ServiceListResponse(items=items, total=total, limit=limit, offset=offset)
