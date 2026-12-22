"""Router Registrasi Kunjungan (kontrak 6.1 + 6.5). Get/daftar kunjungan menyusul."""

import uuid
from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query

from app.core.security import CurrentUser, require_role
from app.db import SessionDep
from app.models import User
from app.schemas.common import (
    FORBIDDEN,
    PATIENT_NOT_FOUND,
    UNAUTHORIZED,
    VALIDATION,
    VISIT_NOT_FOUND,
    error_examples,
    error_response,
)
from app.schemas.visit import (
    VisitCreate,
    VisitCreated,
    VisitDetail,
    VisitEstimation,
    VisitListResponse,
    VisitStatusUpdate,
    WalkInCreate,
)
from app.services import visit_service

PasienOnly = Annotated[User, Depends(require_role("pasien"))]
BidanOnly = Annotated[User, Depends(require_role("bidan"))]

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

_BOOKING_NOT_FOUND = error_examples(
    "Profil pasien atau layanan tidak ada (atau pasien milik akun lain)",
    {
        "pasien_tidak_ada": {
            "summary": "patient_id tidak ada / milik akun lain",
            "value": {"code": "NOT_FOUND", "message": "Pasien tidak ditemukan"},
        },
        "layanan_tidak_ada": {
            "summary": "service_id tidak ada di master layanan",
            "value": {"code": "NOT_FOUND", "message": "Layanan tidak ditemukan"},
        },
    },
)

_CANCEL_FORBIDDEN = error_response(
    "Role tidak bisa membatalkan kunjungan",
    "FORBIDDEN",
    "Role ini tidak bisa membatalkan kunjungan",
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
        404: _BOOKING_NOT_FOUND,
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
      17:00–21:00 (240 menit).
    - Nomor antrean dari `next_queue_number(tanggal, sesi)`, diambil dalam
      transaksi yang sama dengan INSERT; nomor yang ditolak tidak terbakar.
    - **Persalinan (`IBU_BERSALIN`)** tetap bisa dibooking lewat aplikasi
      (durasi 0 menit, tidak tertahan kuota; hari tutup tetap 409
      `CLINIC_CLOSED`). Untuk kasus darurat, bidan juga bisa memakai
      `POST /visits/walk-in` (kontrak 6.8).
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


_WALKIN_NOT_FOUND = error_examples(
    "Profil pasien atau layanan persalinan tidak ada",
    {
        "pasien_tidak_ada": {
            "summary": "patient_id tidak ada / sudah dihapus atau digabung",
            "value": {"code": "NOT_FOUND", "message": "Pasien tidak ditemukan"},
        },
        "layanan_tidak_ada": {
            "summary": "Layanan IBU_BERSALIN tidak ada di master layanan",
            "value": {"code": "NOT_FOUND", "message": "Layanan tidak ditemukan"},
        },
    },
)


@router.post(
    "/visits/walk-in",
    response_model=VisitCreated,
    status_code=201,
    summary="Pendaftaran darurat persalinan (walk-in)",
    responses={
        401: UNAUTHORIZED,
        403: FORBIDDEN,
        404: _WALKIN_NOT_FOUND,
        409: error_response(
            "Pasien sudah punya kunjungan persalinan aktif hari ini",
            "VISIT_DUPLICATE",
            "Pasien sudah terdaftar pada layanan ini di tanggal tersebut",
        ),
        422: VALIDATION,
    },
)
async def create_walk_in(
    payload: WalkInCreate, session: SessionDep, user: BidanOnly
) -> VisitCreated:
    """Pendaftaran darurat persalinan oleh bidan (kontrak 6.8).

    - Layanan **tetap** `IBU_BERSALIN`; tidak ada parameter `service_id`.
    - `visit_date` = hari ini, `sesi` = `pagi_siang` bila sebelum 12:00,
      selain itu `sore_malam` (Asia/Jakarta).
    - Status langsung `diperiksa` (`started_at` terisi) — pasien darurat
      langsung dilayani.
    - Hari tutup, kuota, dan jendela tanggal **tidak diperiksa** (darurat).
    - Nomor antrean tetap dari `next_queue_number()`, tanpa nomor prioritas.
    - Duplikat tetap berlaku: 409 `VISIT_DUPLICATE` bila pasien sudah punya
      kunjungan persalinan aktif hari ini.
    """
    visit, service = await visit_service.create_walk_in(session, user, payload)
    return VisitCreated(
        id=visit.id,
        patient_id=visit.patient_id,
        service=service,
        visit_date=visit.visit_date,
        sesi=visit.sesi,
        queue_number=visit.queue_number,
        status=visit.status,
    )


@router.post(
    "/visits/{visit_id}/cancel",
    response_model=VisitDetail,
    summary="Batalkan kunjungan",
    responses={
        401: UNAUTHORIZED,
        403: _CANCEL_FORBIDDEN,
        404: VISIT_NOT_FOUND,
        409: error_response(
            "Status kunjungan tidak mengizinkan pembatalan",
            "VISIT_NOT_CANCELLABLE",
            "Kunjungan ini tidak bisa dibatalkan pada status sekarang",
        ),
        422: VALIDATION,
    },
)
async def cancel_visit(
    visit_id: uuid.UUID, session: SessionDep, user: CurrentUser
) -> VisitDetail:
    """Batalkan kunjungan (kontrak 6.5).

    - Pasien pemilik hanya boleh saat `antre`; kunjungan milik akun lain 404.
    - Bidan boleh saat `antre` atau `diperiksa`.
    - Status `selesai`/`batal` ditolak 409 `VISIT_NOT_CANCELLABLE`.
    - Nomor antrean tidak dipakai ulang (antrean bisa melompat) dan kuota
      sesi otomatis terbebas.
    """
    visit = await visit_service.cancel_visit(session, user, visit_id)
    patient, service = await visit_service.get_visit_detail_context(session, visit)
    return VisitDetail(**visit_service.visit_detail(visit, patient, service))

_ESTIMATION_NOT_FOUND = error_examples(
    "Kunjungan tidak ada, milik akun lain, atau sudah selesai/batal",
    {
        "tidak_ada": {
            "summary": "Tidak ada atau milik akun lain",
            "value": {"code": "NOT_FOUND", "message": "Kunjungan tidak ditemukan"},
        },
        "sudah_selesai": {
            "summary": "Status sudah selesai atau batal (bukan lagi antre/diperiksa)",
            "value": {"code": "NOT_FOUND", "message": "Kunjungan tidak ditemukan"},
        },
    },
)


@router.get(
    "/estimation",
    response_model=VisitEstimation,
    summary="Estimasi waktu tunggu kunjungan",
    responses={
        401: UNAUTHORIZED,
        404: _ESTIMATION_NOT_FOUND,
        422: VALIDATION,
    },
)
async def get_estimation(
    visit_id: uuid.UUID, session: SessionDep, user: CurrentUser
) -> VisitEstimation:
    """Estimasi antrean untuk satu kunjungan (kontrak 6.4).

    - `antrean_di_depan` = jumlah kunjungan `antre`/`diperiksa` dengan nomor
      lebih kecil pada tanggal + sesi yang sama.
    - `estimasi_menit` = jumlah durasi layanan mereka. Pasien yang sedang
      `diperiksa` dihitung **penuh** durasinya, jadi estimasi cenderung
      sedikit lebih panjang (sesuai kontrak).
    - `perkiraan_dipanggil` = `max(sekarang, awal sesi)` + `estimasi_menit`
      (awal sesi: 09:00 pagi, 17:00 sore). Booking sebelum klinik buka dijawab
      dengan jam buka, bukan jam mendaftar.
    - Kunjungan yang sudah `selesai`/`batal`, atau milik akun lain: 404.
    """
    data = await visit_service.get_estimation(session, user, visit_id)
    return VisitEstimation(**data)


@router.get(
    "/visits",
    response_model=VisitListResponse,
    summary="Daftar kunjungan",
    responses={
        401: UNAUTHORIZED,
        403: FORBIDDEN,
        404: PATIENT_NOT_FOUND,
        422: VALIDATION,
    },
)
async def list_visits(
    session: SessionDep,
    user: CurrentUser,
    patient_id: Annotated[uuid.UUID | None, Query()] = None,
    status: Annotated[
        Literal["antre", "diperiksa", "selesai", "batal"] | None, Query()
    ] = None,
    visit_date: Annotated[date | None, Query()] = None,
    date_from: Annotated[date | None, Query()] = None,
    date_to: Annotated[date | None, Query()] = None,
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> VisitListResponse:
    """Daftar kunjungan (kontrak 6.2).

    - **Pasien**: hanya kunjungan dari profil miliknya. Bila `patient_id`
      diisi dengan profil akun lain, response 404 (bukan list kosong).
    - **Bidan**: semua kunjungan.
    - Filter opsional: `status`, `visit_date` (tanggal persis),
      `date_from`/`date_to` (rentang), plus pagination `limit`/`offset`.
    - Urut: tanggal terbaru dulu, lalu sesi, lalu nomor antrean.
    """
    items, total = await visit_service.list_visits(
        session,
        user,
        patient_id=patient_id,
        status=status,
        visit_date=visit_date,
        date_from=date_from,
        date_to=date_to,
        limit=limit,
        offset=offset,
    )
    return VisitListResponse(items=items, total=total, limit=limit, offset=offset)


@router.get(
    "/visits/{visit_id}",
    response_model=VisitDetail,
    summary="Detail kunjungan",
    responses={
        401: UNAUTHORIZED,
        404: VISIT_NOT_FOUND,
        422: VALIDATION,
    },
)
async def get_visit(
    visit_id: uuid.UUID, session: SessionDep, user: CurrentUser
) -> VisitDetail:
    """Detail satu kunjungan (kontrak 6.3).

    - Pasien hanya boleh melihat kunjungan milik profilnya sendiri.
    - Bidan boleh melihat semua kunjungan.
    - Tidak ada atau milik akun lain: 404 (sengaja sama, agar keberadaan
      data tidak bisa dicek).

    Bentuk response = Kunjungan detail: data ringkas + `keluhan` dan
    timestamp (`registered_at`, `started_at`, `finished_at`).
    """
    visit = await visit_service.get_visit(session, user, visit_id)
    patient, service = await visit_service.get_visit_detail_context(session, visit)
    return VisitDetail(**visit_service.visit_detail(visit, patient, service))


@router.patch(
    "/visits/{visit_id}/status",
    response_model=VisitDetail,
    summary="Ubah status kunjungan (bidan)",
    responses={
        401: UNAUTHORIZED,
        403: error_response(
            "Hanya bidan yang boleh mengubah status",
            "FORBIDDEN",
            "Hanya bidan yang bisa mengubah status kunjungan",
        ),
        404: VISIT_NOT_FOUND,
        409: error_response(
            "Transisi status tidak sah (alur: antre -> diperiksa -> selesai)",
            "INVALID_STATUS_TRANSITION",
            "Status tidak bisa diubah dari 'selesai' ke 'diperiksa'. "
            "Alur: antre -> diperiksa -> selesai",
        ),
        422: VALIDATION,
    },
)
async def update_visit_status(
    visit_id: uuid.UUID,
    payload: VisitStatusUpdate,
    session: SessionDep,
    user: CurrentUser,
) -> VisitDetail:
    """Ubah status kunjungan (kontrak 6.6). Khusus bidan.

    Alur ketat dan hanya maju satu langkah:

    - `antre` -> `diperiksa`: mengisi `started_at`.
    - `diperiksa` -> `selesai`: mengisi `finished_at`.

    Selain itu (termasuk lompat `antre` -> `selesai`, atau mengulang status
    yang sama) ditolak 409 `INVALID_STATUS_TRANSITION`. Pembatalan memakai
    `POST /visits/{id}/cancel`, bukan endpoint ini.
    """
    visit = await visit_service.update_status(session, user, visit_id, payload.status)
    patient, service = await visit_service.get_visit_detail_context(session, visit)
    return VisitDetail(**visit_service.visit_detail(visit, patient, service))
