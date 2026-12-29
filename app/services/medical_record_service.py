"""Logika rekam medis SOAP (kontrak §7).

Aturan kunci:
- Hanya bidan yang boleh mengisi; `examined_by` diambil dari akun login.
- Sekali simpan, tidak ada edit (`RECORD_EXISTS` bila sudah ada).
- Ditolak bila kunjungan `batal` atau masih `antre` (`VISIT_NOT_EXAMINABLE`).
- Pasien pemilik hanya melihat `patient_note` + `next_control_date`.
"""

import uuid

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ApiError
from app.models import MedicalRecord, Patient, Service, User, Visit
from app.schemas.medical_record import (
    MedicalRecordCreate,
    MedicalRecordOutBidan,
    MedicalRecordOutPasien,
)

_RECORD_EXISTS_MESSAGE = "Rekam medis untuk kunjungan ini sudah ada"
_NOT_EXAMINABLE_MESSAGE = "Kunjungan belum bisa diisi rekam medis (masih antre atau batal)"
_RECORD_NOT_FOUND_MESSAGE = "Rekam medis tidak ditemukan"

# Layanan yang mendukung jadwal berulang (mudah ditambah bila kebijakan berubah).
_RECURRING_KODE = {"KB", "IMUNISASI"}
_RECURRING_TANPA_TANGGAL = "Pasien berulang wajib mengisi next_control_date"
_RECURRING_LAYANAN = (
    "Layanan ini tidak mendukung jadwal berulang (hanya KB dan Imunisasi)"
)
_RECURRING_TANGGAL = "Tanggal kontrol harus setelah tanggal kunjungan"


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
        is_recurring=record.is_recurring,
        obat=record.obat or [],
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

    if data.is_recurring:
        if data.next_control_date is None:
            raise ApiError(
                code="VALIDATION_ERROR",
                message=_RECURRING_TANPA_TANGGAL,
                status_code=422,
            )
        service = await session.get(Service, visit.service_id)
        if service is None or service.kode not in _RECURRING_KODE:
            raise ApiError(
                code="VALIDATION_ERROR",
                message=_RECURRING_LAYANAN,
                status_code=422,
            )
        if data.next_control_date <= visit.visit_date:
            raise ApiError(
                code="VALIDATION_ERROR",
                message=_RECURRING_TANGGAL,
                status_code=422,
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
        is_recurring=data.is_recurring,
        obat=data.obat,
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


async def get_history(
    session: AsyncSession,
    user: User,
    *,
    patient_id: uuid.UUID | None = None,
    date_from=None,
    date_to=None,
    limit: int = 20,
    offset: int = 0,
) -> tuple[list[dict], int]:
    """Riwayat kedatangan per pasien (kontrak 7.1).

    Hanya kunjungan yang **sudah punya rekam medis** yang muncul. Hasil
    dikelompokkan per pasien; `total` menghitung jumlah pasien (bukan jumlah
    rekam medis). Rekam medis di dalam grup diurutkan tanggal terbaru dulu.

    - Pasien: hanya profil miliknya. `patient_id` milik akun lain -> 404.
    - Bidan: semua pasien.
    """
    filters = []
    if user.role == "pasien":
        if patient_id is not None:
            owned = await session.scalar(
                select(Patient.id).where(
                    Patient.id == patient_id, Patient.user_id == user.id
                )
            )
            if owned is None:
                raise ApiError(
                    code="NOT_FOUND", message="Pasien tidak ditemukan", status_code=404
                )
            filters.append(Patient.id == patient_id)
        else:
            filters.append(Patient.user_id == user.id)
    elif patient_id is not None:
        filters.append(Patient.id == patient_id)

    if date_from is not None:
        filters.append(Visit.visit_date >= date_from)
    if date_to is not None:
        filters.append(Visit.visit_date <= date_to)

    # 1) Pasien yang punya rekam medis sesuai filter (untuk pagination & total)
    grup = (
        select(Patient.id)
        .join(Visit, Visit.patient_id == Patient.id)
        .join(MedicalRecord, MedicalRecord.visit_id == Visit.id)
        .where(*filters)
        .group_by(Patient.id, Patient.created_at)
        .order_by(Patient.created_at, Patient.id)
    )
    total = await session.scalar(select(func.count()).select_from(grup.subquery()))
    patient_ids = (
        await session.scalars(grup.limit(limit).offset(offset))
    ).all()

    if not patient_ids:
        return [], int(total or 0)

    # 2) Ambil rekam medis untuk pasien-pasien tersebut
    rows = (
        await session.execute(
            select(MedicalRecord, Visit, Patient, Service)
            .join(Visit, Visit.id == MedicalRecord.visit_id)
            .join(Patient, Patient.id == Visit.patient_id)
            .join(Service, Service.id == Visit.service_id)
            .where(
                Patient.id.in_(patient_ids),
                *[f for f in filters if f is not None],
            )
            .order_by(Visit.visit_date.desc(), Visit.queue_number.desc())
        )
    ).all()

    per_pasien: dict[uuid.UUID, dict] = {}
    for record, visit, patient, service in rows:
        grup_pasien = per_pasien.setdefault(
            patient.id,
            {
                "patient": {
                    "id": patient.id,
                    "no_rm": patient.no_rm,
                    "nama_lengkap": patient.nama_lengkap,
                },
                "records": [],
            },
        )
        grup_pasien["records"].append(
            {
                "visit_id": visit.id,
                "visit_date": visit.visit_date,
                "service": {"id": service.id, "nama": service.nama},
                "keluhan": visit.keluhan,
                "patient_note": record.patient_note,
                "next_control_date": record.next_control_date,
            }
        )

    items = [per_pasien[pid] for pid in patient_ids if pid in per_pasien]
    return items, int(total or 0)
