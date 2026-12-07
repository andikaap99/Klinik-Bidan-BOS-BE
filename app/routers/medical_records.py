"""Router Rekam Medis (kontrak §7)."""

import uuid
from datetime import date
from typing import Annotated

from fastapi import APIRouter, Query

from app.core.security import CurrentUser
from app.db import SessionDep
from app.schemas.common import (
    FORBIDDEN,
    NOT_FOUND,
    PATIENT_NOT_FOUND,
    UNAUTHORIZED,
    VALIDATION,
    error_examples,
)
from app.schemas.medical_record import (
    HistoryResponse,
    MedicalRecordCreate,
    MedicalRecordOutBidan,
    MedicalRecordOutPasien,
)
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

@router.get(
    "/visits/{visit_id}/medical_record",
    response_model=MedicalRecordOutBidan | MedicalRecordOutPasien,
    summary="Detail rekam medis kunjungan",
    responses={
        200: {
            "description": (
                "Bidan: tampilan penuh. Pasien pemilik: hanya `visit_id`, "
                "`patient_note`, `next_control_date`."
            ),
            "content": {
                "application/json": {
                    "examples": {
                        "bidan": {
                            "summary": "Response untuk bidan (penuh)",
                            "value": {
                                "visit_id": "9a1b2c3d-0000-0000-0000-000000000009",
                                "subjective": "Mual sejak 3 hari",
                                "objective": {
                                    "tekanan_darah": "110/70",
                                    "berat_badan": 58,
                                    "djj": 140,
                                },
                                "assessment": "Hamil 12 minggu, emesis gravidarum",
                                "plan": "Edukasi nutrisi, vitamin B6",
                                "service_details": {
                                    "hpht": "2026-08-01",
                                    "usia_kehamilan_minggu": 12,
                                },
                                "patient_note": "Perbanyak minum dan istirahat",
                                "next_control_date": "2026-11-20",
                                "examined_by": "3f2c9a52-0000-0000-0000-000000000001",
                                "created_at": "2026-10-20T10:30:00+07:00",
                            },
                        },
                        "pasien": {
                            "summary": "Response untuk pasien pemilik (terbatas)",
                            "value": {
                                "visit_id": "9a1b2c3d-0000-0000-0000-000000000009",
                                "patient_note": "Perbanyak minum dan istirahat",
                                "next_control_date": "2026-11-20",
                            },
                        },
                    }
                }
            },
        },
        401: UNAUTHORIZED,
        404: error_examples(
            "Kunjungan tidak ada, milik akun lain, atau rekam medis belum dibuat",
            {
                "tidak_ada": {
                    "summary": "Kunjungan tidak ada / milik akun lain",
                    "value": {"code": "NOT_FOUND", "message": "Kunjungan tidak ditemukan"},
                },
                "belum_dibuat": {
                    "summary": "Rekam medis belum dibuat",
                    "value": {
                        "code": "NOT_FOUND",
                        "message": "Rekam medis tidak ditemukan",
                    },
                },
            },
        ),
        422: VALIDATION,
    },
)
async def get_medical_record(
    visit_id: uuid.UUID, session: SessionDep, user: CurrentUser
):
    """Detail rekam medis satu kunjungan (kontrak 7.2).

    - **Bidan** menerima seluruh isi SOAP.
    - **Pasien pemilik** hanya menerima `patient_note` dan `next_control_date`
      (catatan bidan untuk dirinya) — data medis internal tidak dibuka.
    - Rekam medis belum dibuat → 404 `NOT_FOUND`.
    """
    record, _visit, _patient = await medical_record_service.get_record(
        session, user, visit_id
    )
    if user.role == "bidan":
        return medical_record_service.to_bidan(record)
    return medical_record_service.to_pasien(record)


@router.get(
    "/medical_record",
    response_model=HistoryResponse,
    summary="Riwayat kedatangan pasien",
    responses={
        401: UNAUTHORIZED,
        403: FORBIDDEN,
        404: PATIENT_NOT_FOUND,
        422: VALIDATION,
    },
)
async def get_history(
    session: SessionDep,
    user: CurrentUser,
    patient_id: Annotated[uuid.UUID | None, Query()] = None,
    date_from: Annotated[date | None, Query()] = None,
    date_to: Annotated[date | None, Query()] = None,
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> HistoryResponse:
    """Riwayat kedatangan dikelompokkan per pasien (kontrak 7.1).

    - **Pasien**: hanya riwayat profil miliknya; `patient_id` akun lain → 404.
    - **Bidan**: semua pasien, boleh memfilter `patient_id`.
    - Hanya kunjungan yang **sudah punya rekam medis** yang tampil.
    - `records` di dalam tiap pasien diurutkan tanggal terbaru dulu.
    - `total` menghitung **jumlah pasien** dalam hasil (bukan jumlah rekam medis).
    """
    items, total = await medical_record_service.get_history(
        session,
        user,
        patient_id=patient_id,
        date_from=date_from,
        date_to=date_to,
        limit=limit,
        offset=offset,
    )
    return HistoryResponse(items=items, total=total, limit=limit, offset=offset)
