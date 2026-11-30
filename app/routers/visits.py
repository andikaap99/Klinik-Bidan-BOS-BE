"""Router Registrasi Kunjungan (kontrak 6.1). Get/daftar kunjungan menyusul."""

from typing import Annotated

from fastapi import APIRouter, Depends

from app.core.security import require_role
from app.db import SessionDep
from app.models import User
from app.schemas.common import (
    FORBIDDEN,
    NOT_FOUND,
    UNAUTHORIZED,
    VALIDATION,
    error_examples,
)
from app.schemas.visit import VisitCreate, VisitCreated
from app.services import visit_service

PasienOnly = Annotated[User, Depends(require_role("pasien"))]

_CONFLICTS = error_examples(
    "Konflik aturan bisnis booking (duplikat, hari tutup, kuota sesi)",
    {
        "duplikat": {
            "summary": "Layanan sama di tanggal yang sama",
            "value": {
                "code": "VISIT_DUPLICATE",
                "message": "Pasien sudah terdaftar pada layanan ini di tanggal tersebut",
            },
        },
        "hari_tutup": {
            "summary": "Tanggal/sesi masuk clinic_closures",
            "value": {
                "code": "CLINIC_CLOSED",
                "message": "Klinik tutup pada tanggal tersebut, pilih tanggal lain",
            },
        },
        "kuota_penuh": {
            "summary": "Sisa waktu sesi tidak cukup untuk durasi layanan",
            "value": {
                "code": "QUOTA_EXCEEDED",
                "message": (
                    "Kuota sesi pada tanggal tersebut sudah penuh, "
                    "pilih tanggal atau sesi lain"
                ),
            },
        },
    },
)

router = APIRouter(tags=["kunjungan"])


@router.post(
    "/visits",
    response_model=VisitCreated,
    status_code=201,
    summary="Booking kunjungan (registrasi online)",
    responses={
        401: UNAUTHORIZED,
        403: FORBIDDEN,
        404: NOT_FOUND,
        409: _CONFLICTS,
        422: VALIDATION,
    },
)
async def create_visit(
    payload: VisitCreate, session: SessionDep, user: PasienOnly
) -> VisitCreated:
    """Booking kunjungan oleh pasien pemilik profil.

    Aturan yang berlaku (kontrak 6.1 + Jira 2.4.2):

    - `patient_id` harus milik akun yang login; selain itu 404.
    - Tanggal kunjungan: hari ini s/d H+7 (zona Asia/Jakarta).
    - Satu pasien tidak bisa booking layanan yang sama dua kali di tanggal
      yang sama (409 `VISIT_DUPLICATE`), kecuali yang sebelumnya batal.
    - Hari tutup dari `clinic_closures` ditolak 409 `CLINIC_CLOSED`
      (sesi NULL = seharian, selain itu hanya sesi tersebut).
    - Kuota sesi berbasis durasi: sisa = panjang sesi − durasi kunjungan
      aktif. Ditolak 409 `QUOTA_EXCEEDED` bila durasi layanan melebihi
      sisa + toleransi. Sesi pagi 09:00–12:00 (180 menit), sore
      16:00–21:00 (300 menit).
    - Nomor antrean dari `next_queue_number(tanggal, sesi)`, diambil dalam
      transaksi yang sama dengan INSERT; nomor yang ditolak tidak terbakar.
    """
    visit, service = await visit_service.create_visit(session, user, payload)
    return VisitCreated(
        id=visit.id,
        patient_id=visit.patient_id,
        service=service,
        visit_date=visit.visit_date,
        sesi=visit.sesi,
        queue_number=visit.queue_number,
        status=visit.status,
    )