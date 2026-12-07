"""Logika rekam medis SOAP (kontrak §7).

Aturan kunci:
- Hanya bidan yang boleh mengisi; `examined_by` diambil dari akun login.
- Sekali simpan, tidak ada edit (`RECORD_EXISTS` bila sudah ada).
- Ditolak bila kunjungan `batal` atau masih `antre` (`VISIT_NOT_EXAMINABLE`).
- Pasien pemilik hanya melihat `patient_note` + `next_control_date`.
"""

import uuid

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ApiError
from app.models import MedicalRecord, Patient, User, Visit
from app.schemas.medical_record import (
    MedicalRecordCreate,
    MedicalRecordOutBidan,
    MedicalRecordOutPasien,
)

_RECORD_EXISTS_MESSAGE = "Rekam medis untuk kunjungan ini sudah ada"
_NOT_EXAMINABLE_MESSAGE = "Kunjungan belum bisa diisi rekam medis (masih antre atau batal)"
_RECORD_NOT_FOUND_MESSAGE = "Rekam medis tidak ditemukan"


def _record_not_found() -> ApiError:
    return ApiError(
        code="NOT_FOUND", message=_RECORD_NOT_FOUND_MESSAGE, status_code=404
    )


def to_bidan(record: MedicalRecord) -> MedicalRecordOutBidan:
    return MedicalRecordOutBidan(
        visit_id=record.visit_id,
        subjective=record.subjective,
        objective=record.objective or {},
        assessment=record.assessment,
        plan=record.plan,
        service_details=record.service_details or {},
        patient_note=record.patient_note,
        next_control_date=record.next_control_date,
        examined_by=record.examined_by,
        created_at=record.created_at,
    )


def to_pasien(record: MedicalRecord) -> MedicalRecordOutPasien:
    return MedicalRecordOutPasien(
        visit_id=record.visit_id,
        patient_note=record.patient_note,
        next_control_date=record.next_control_date,
    )


async def create_record(
    session: AsyncSession,
    user: User,
    visit_id: uuid.UUID,
    data: MedicalRecordCreate,
) -> tuple[MedicalRecord, Visit, Patient]:
    """Isi rekam medis (kontrak 7.3). Khusus bidan."""
    if user.role != "bidan":
        raise ApiError(
            code="FORBIDDEN",
            message="Hanya bidan yang bisa mengisi rekam medis",
            status_code=403,
        )

    visit = await session.get(Visit, visit_id)
    if visit is None:
        raise ApiError(code="NOT_FOUND", message="Kunjungan tidak ditemukan", status_code=404)

    patient = await session.get(Patient, visit.patient_id)
    if patient is None:
        raise ApiError(code="NOT_FOUND", message="Kunjungan tidak ditemukan", status_code=404)

    if visit.status in ("antre", "batal"):
        raise ApiError(
            code="VISIT_NOT_EXAMINABLE",
            message=_NOT_EXAMINABLE_MESSAGE,
            status_code=409,
        )

    existing = await session.scalar(
        select(MedicalRecord.id).where(MedicalRecord.visit_id == visit_id)
    )
    if existing is not None:
        raise ApiError(code="RECORD_EXISTS", message=_RECORD_EXISTS_MESSAGE, status_code=409)

    record = MedicalRecord(
        visit_id=visit_id,
        examined_by=user.id,
        subjective=data.subjective,
        objective=data.objective,
        assessment=data.assessment,
        plan=data.plan,
        service_details=data.service_details,
        patient_note=data.patient_note,
        next_control_date=data.next_control_date,
    )
    session.add(record)
    try:
        await session.commit()
    except IntegrityError as exc:
        # Race: unique index visit_id menahan dua simpan bersamaan
        raise ApiError(
            code="RECORD_EXISTS", message=_RECORD_EXISTS_MESSAGE, status_code=409
        ) from exc
    await session.refresh(record)
    return record, visit, patient

async def get_record(
    session: AsyncSession, user: User, visit_id: uuid.UUID
) -> tuple[MedicalRecord, Visit, Patient]:
    """Detail rekam medis satu kunjungan (kontrak 7.2).

    - **Bidan**: tampilan penuh.
    - **Pasien pemilik**: hanya `visit_id`, `patient_note`, `next_control_date`.
    - Pasien lain / kunjungan tidak ada / rekam medis belum dibuat: 404.
    """
    visit = await session.get(Visit, visit_id)
    if visit is None:
        raise ApiError(code="NOT_FOUND", message="Kunjungan tidak ditemukan", status_code=404)

    patient = await session.get(Patient, visit.patient_id)
    if patient is None:
        raise ApiError(code="NOT_FOUND", message="Kunjungan tidak ditemukan", status_code=404)

    if user.role == "pasien" and patient.user_id != user.id:
        # Samakan dengan "tidak ada" agar kepemilikan tidak bisa ditebak
        raise ApiError(
            code="NOT_FOUND", message="Kunjungan tidak ditemukan", status_code=404
        )

    record = await session.scalar(
        select(MedicalRecord).where(MedicalRecord.visit_id == visit_id)
    )
    if record is None:
        raise _record_not_found()
    return record, visit, patient
