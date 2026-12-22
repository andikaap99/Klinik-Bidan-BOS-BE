"""Logika Profil Pasien (kontrak bagian 4).

Aturan:
- Satu akun bisa punya banyak profil; satu profil dimiliki satu akun.
- Backend mencari dulu sebelum membuat baru: NIK untuk dewasa, kombinasi
  nama + tanggal lahir + penanggung jawab untuk bayi. Duplikat -> 409
  PATIENT_EXISTS dengan pesan umum (tidak membocorkan pemilik data).
- NIK tidak bisa diubah lewat endpoint; bidan tidak bisa mengubah profil.
"""

from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ApiError
from app.models import Patient, User
from app.schemas.patient import PatientCreate, PatientItem, PatientListResponse, PatientUpdate

_EXISTS_MESSAGE = "Data sudah terdaftar, hubungi klinik"
_NOT_FOUND_MESSAGE = "Pasien tidak ditemukan"
_FORBIDDEN_UPDATE_MESSAGE = "Bidan tidak bisa mengubah profil pasien"


def _patient_not_found() -> ApiError:
    return ApiError(code="NOT_FOUND", message=_NOT_FOUND_MESSAGE, status_code=404)


async def _assert_not_duplicate(
    session: AsyncSession,
    *,
    nik: str | None,
    nama_lengkap: str,
    tanggal_lahir,
    nama_penanggung_jawab: str | None,
    exclude_id=None,
) -> None:
    """Deteksi duplikat lintas akun (kontrak 4.2), dipakai create & update.

    `exclude_id` dipakai saat PATCH agar pasien tidak dianggap bentrok dengan
    dirinya sendiri.
    """
    if nik:
        query = select(Patient.id).where(Patient.nik == nik)
    else:
        # Aturan bayi: nama + tanggal lahir + penanggung jawab (nama tak peka huruf besar)
        query = select(Patient.id).where(
            func.lower(Patient.nama_lengkap) == nama_lengkap.lower(),
            Patient.tanggal_lahir == tanggal_lahir,
            func.coalesce(Patient.nama_penanggung_jawab, "")
            == (nama_penanggung_jawab or ""),
        )
    if exclude_id is not None:
        query = query.where(Patient.id != exclude_id)
    if await session.scalar(query) is not None:
        raise ApiError(code="PATIENT_EXISTS", message=_EXISTS_MESSAGE, status_code=409)


async def _check_duplicate(session: AsyncSession, data: PatientCreate) -> None:
    """Duplikat saat membuat profil baru (kontrak 4.2)."""
    await _assert_not_duplicate(
        session,
        nik=data.nik,
        nama_lengkap=data.nama_lengkap,
        tanggal_lahir=data.tanggal_lahir,
        nama_penanggung_jawab=data.nama_penanggung_jawab,
    )


def _like_pattern(q: str) -> str:
    """Pola ILIKE aman: `%`/`_`/`\\` dari user di-escape, bukan wildcard."""
    aman = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{aman}%"


async def list_patients(
    session: AsyncSession,
    user: User,
    limit: int,
    offset: int,
    q: str | None = None,
) -> PatientListResponse:
    """Pasien: profil miliknya. Bidan: semua profil aktif + pencarian `q`.

    `q` mencocokkan `nama_lengkap` atau `no_rm` (tidak peka huruf besar).
    """
    if user.role not in ("pasien", "bidan"):
        raise ApiError(
            code="FORBIDDEN", message="Role tidak diizinkan untuk endpoint ini", status_code=403
        )
    base = select(Patient).where(
        Patient.deleted_at.is_(None),
        Patient.merged_into_id.is_(None),
    )
    if user.role == "pasien":
        base = base.where(Patient.user_id == user.id)
    if q and q.strip():
        pola = _like_pattern(q.strip())
        base = base.where(
            or_(
                Patient.nama_lengkap.ilike(pola, escape="\\"),
                Patient.no_rm.ilike(pola, escape="\\"),
            )
        )
    total = await session.scalar(select(func.count()).select_from(base.subquery()))
    patients = (
        await session.scalars(
            base.order_by(Patient.created_at, Patient.id).limit(limit).offset(offset)
        )
    ).all()
    return PatientListResponse(
        items=[PatientItem.model_validate(p) for p in patients],
        total=total,
        limit=limit,
        offset=offset,
    )


async def create_patient(session: AsyncSession, user: User, data: PatientCreate) -> Patient:
    """Pasien: profil milik akun. Bidan: profil tanpa akun (`user_id` NULL).

    Profil buatan bidan dipakai untuk pendaftaran darurat (walk-in) bila
    pasien belum punya akun/profil.
    """
    if user.role not in ("pasien", "bidan"):
        raise ApiError(
            code="FORBIDDEN", message="Role tidak diizinkan untuk endpoint ini", status_code=403
        )
    await _check_duplicate(session, data)
    patient = Patient(
        user_id=user.id if user.role == "pasien" else None, **data.model_dump()
    )
    session.add(patient)
    try:
        await session.commit()
    except IntegrityError as exc:
        # Race: unique index NIK menahan dua request NIK sama bersamaan
        raise ApiError(code="PATIENT_EXISTS", message=_EXISTS_MESSAGE, status_code=409) from exc
    await session.refresh(patient)
    return patient


async def _get_visible(session: AsyncSession, patient_id, user: User) -> Patient:
    """Detail: pemilik atau bidan (baca). Bukan pemilik / sudah hapus/merge -> 404."""
    patient = await session.get(Patient, patient_id)
    if (
        patient is None
        or patient.deleted_at is not None
        or patient.merged_into_id is not None
        or (user.role != "bidan" and patient.user_id != user.id)
    ):
        raise _patient_not_found()
    return patient


async def get_patient(session: AsyncSession, user: User, patient_id) -> Patient:
    return await _get_visible(session, patient_id, user)


async def update_patient(
    session: AsyncSession, user: User, patient_id, data: PatientUpdate
) -> Patient:
    patient = await _get_visible(session, patient_id, user)
    if user.role == "bidan":
        # Kontrak: bidan hanya baca; perubahan profil khusus pemilik
        raise ApiError(code="FORBIDDEN", message=_FORBIDDEN_UPDATE_MESSAGE, status_code=403)
    if patient.user_id != user.id:
        raise _patient_not_found()

    changes = data.model_dump(exclude_unset=True)

    # Nilai efektif setelah PATCH: aturan duplikat (kontrak 4.2) juga berlaku
    # di sini agar tidak bisa diakali lewat endpoint ubah. Pasien sendiri
    # dikecualikan lewat exclude_id.
    await _assert_not_duplicate(
        session,
        nik=patient.nik,
        nama_lengkap=changes.get("nama_lengkap", patient.nama_lengkap),
        tanggal_lahir=changes.get("tanggal_lahir", patient.tanggal_lahir),
        nama_penanggung_jawab=changes.get(
            "nama_penanggung_jawab", patient.nama_penanggung_jawab
        ),
        exclude_id=patient.id,
    )

    for field, value in changes.items():
        setattr(patient, field, value)
    try:
        await session.commit()
    except IntegrityError as exc:
        raise ApiError(
            code="PATIENT_EXISTS", message=_EXISTS_MESSAGE, status_code=409
        ) from exc
    await session.refresh(patient)
    return patient
