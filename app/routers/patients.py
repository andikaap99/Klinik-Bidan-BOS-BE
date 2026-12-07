"""Router Profil Pasien (kontrak bagian 4)."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query

from app.core.security import CurrentUser, require_role
from app.db import SessionDep
from app.models import User
from app.schemas.common import (
    FORBIDDEN,
    PATIENT_NOT_FOUND,
    UNAUTHORIZED,
    VALIDATION,
    error_response,
)
from app.schemas.patient import (
    PatientCreate,
    PatientListResponse,
    PatientOut,
    PatientUpdate,
)
from app.services import patient_service

# Endpoint khusus pasien (kontrak: bidan tidak mendaftar profil)
PasienOnly = Annotated[User, Depends(require_role("pasien"))]

_PATIENT_EXISTS = error_response(
    "Duplikat: NIK sama, atau (tanpa NIK) nama + tanggal lahir + penanggung jawab sama",
    "PATIENT_EXISTS",
    "Data sudah terdaftar, hubungi klinik",
)

router = APIRouter(tags=["pasien"])


@router.get(
    "/patients",
    response_model=PatientListResponse,
    summary="Daftar profil pasien milik akun",
    responses={401: UNAUTHORIZED, 403: FORBIDDEN, 422: VALIDATION},
)
async def list_patients(
    session: SessionDep,
    user: PasienOnly,
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> PatientListResponse:
    """Daftar pasien milik akun yang login."""
    return await patient_service.list_patients(session, user, limit, offset)


@router.post(
    "/patients",
    response_model=PatientOut,
    status_code=201,
    summary="Tambah profil pasien",
    responses={401: UNAUTHORIZED, 403: FORBIDDEN, 409: _PATIENT_EXISTS, 422: VALIDATION},
)
async def create_patient(
    payload: PatientCreate, session: SessionDep, user: PasienOnly
) -> PatientOut:
    """Tambah profil pasien. Backend mencari dulu sebelum membuat (kontrak 4.2)."""
    patient = await patient_service.create_patient(session, user, payload)
    return PatientOut.model_validate(patient)


@router.get(
    "/patients/{patient_id}",
    response_model=PatientOut,
    summary="Detail profil pasien",
    responses={401: UNAUTHORIZED, 404: PATIENT_NOT_FOUND, 422: VALIDATION},
)
async def get_patient(
    patient_id: uuid.UUID, session: SessionDep, user: CurrentUser
) -> PatientOut:
    """Detail: pasien (pemilik) atau bidan (baca). Bukan pemilik: 404."""
    patient = await patient_service.get_patient(session, user, patient_id)
    return PatientOut.model_validate(patient)


@router.patch(
    "/patients/{patient_id}",
    response_model=PatientOut,
    summary="Ubah profil pasien (pemilik)",
    responses={
        401: UNAUTHORIZED,
        403: FORBIDDEN,
        404: PATIENT_NOT_FOUND,
        422: VALIDATION,
    },
)
async def update_patient(
    patient_id: uuid.UUID, payload: PatientUpdate, session: SessionDep, user: CurrentUser
) -> PatientOut:
    """Ubah profil sendiri. NIK tidak bisa diubah; bidan 403."""
    patient = await patient_service.update_patient(session, user, patient_id, payload)
    return PatientOut.model_validate(patient)
