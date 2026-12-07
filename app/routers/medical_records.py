"""Router Rekam Medis (kontrak §7)."""

import uuid

from fastapi import APIRouter

from app.core.security import CurrentUser
from app.db import SessionDep
from app.schemas.common import (
    FORBIDDEN,
    NOT_FOUND,
    UNAUTHORIZED,
    VALIDATION,
    error_examples,
)
from app.schemas.medical_record import MedicalRecordCreate, MedicalRecordOutBidan
from app.services import medical_record_service

_CONFLICTS = error_examples(
    "Konflik penyimpanan rekam medis",
    {
        "sudah_ada": {
            "summary": "Rekam medis kunjungan ini sudah disimpan (tidak ada edit)",
            "value": {
                "code": "RECORD_EXISTS",
                "message": "Rekam medis untuk kunjungan ini sudah ada",
            },
        },
        "belum_bisa": {
            "summary": "Kunjungan masih `antre` atau sudah `batal`",
            "value": {
                "code": "VISIT_NOT_EXAMINABLE",
                "message": "Kunjungan belum bisa diisi rekam medis (masih antre atau batal)",
            },
        },
    },
)

router = APIRouter(tags=["rekam medis"])


@router.post(
    "/visits/{visit_id}/medical_record",
    response_model=MedicalRecordOutBidan,
    status_code=201,
    summary="Isi rekam medis kunjungan (bidan)",
    responses={
        401: UNAUTHORIZED,
        403: FORBIDDEN,
        404: NOT_FOUND,
        409: _CONFLICTS,
        422: VALIDATION,
    },
)
async def create_medical_record(
    visit_id: uuid.UUID,
    payload: MedicalRecordCreate,
    session: SessionDep,
    user: CurrentUser,
) -> MedicalRecordOutBidan:
    """Simpan rekam medis SOAP untuk satu kunjungan (kontrak 7.3).

    - Khusus **bidan**; `examined_by` diisi otomatis dari akun yang login.
    - **Sekali simpan**: bila rekam medis sudah ada → 409 `RECORD_EXISTS`.
      Tidak ada endpoint edit (PUT/PATCH).
    - Ditolak 409 `VISIT_NOT_EXAMINABLE` bila kunjungan masih `antre`
      atau berstatus `batal`.
    - `objective` dan `service_details` adalah **objek JSON bebas**; isi
      key-value sesuai kebutuhan layanan (mis. `tekanan_darah`, `hpht`).
    - Semua field opsional; yang tidak dikirim bernilai `null` (atau `{}`
      untuk dua objek JSON).
    """
    record, _visit, _patient = await medical_record_service.create_record(
        session, user, visit_id, payload
    )
    return medical_record_service.to_bidan(record)