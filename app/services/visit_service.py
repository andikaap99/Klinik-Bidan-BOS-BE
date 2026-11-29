"""Logika Registrasi Kunjungan (kontrak 6.1).

Aturan arsitektur yang wajib:
- Nomor antrean dari `next_queue_number(tanggal, sesi)` di PostgreSQL,
  dipanggil dalam transaksi yang sama dengan INSERT visits, lalu COMMIT.
  Tidak ada operasi lain (jaringan/LLM) di dalamnya.
- Satu pasien tidak boleh mendaftar layanan yang sama dua kali di hari
  yang sama kecuali yang sebelumnya batal (409 VISIT_DUPLICATE).
- Jendela pemesanan: hari ini sampai 7 hari ke depan (keputusan Jira
  2026-11-14), zona Asia/Jakarta.
- Validasi jadwal (Jira 2.4.2): hari tutup dari `clinic_closures`
  (409 CLINIC_CLOSED) dan kuota sesi berbasis durasi layanan
  (409 QUOTA_EXCEEDED).
"""

from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import func, or_, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.errors import ApiError
from app.models import ClinicClosure, Patient, Service, User, Visit
from app.schemas.visit import VisitCreate

_BOOKING_WINDOW_DAYS = 7
_DUPLICATE_MESSAGE = "Pasien sudah terdaftar pada layanan ini di tanggal tersebut"
_CLOSED_MESSAGE = "Klinik tutup pada tanggal tersebut, pilih tanggal lain"
_QUOTA_MESSAGE = "Kuota sesi pada tanggal tersebut sudah penuh, pilih tanggal atau sesi lain"
# Nama constraint partial unique index (pengaman race deteksi duplikat)
_VISIT_DUP_CONSTRAINT = "visits_no_dup_active_uq"
# Status yang masih memakan tempat di antrean (dihitung untuk kuota)
_ACTIVE_STATUSES = ("antre", "diperiksa")


def _today() -> date:
    """'Hari ini' memakai zona aplikasi (Asia/Jakarta), bukan UTC server."""
    return datetime.now(ZoneInfo(get_settings().timezone)).date()


def _validate_booking_window(visit_date: date) -> None:
    today = _today()
    if visit_date < today or visit_date > today + timedelta(days=_BOOKING_WINDOW_DAYS):
        raise ApiError(
            code="VALIDATION_ERROR",
            message=f"Tanggal kunjungan harus hari ini sampai {_BOOKING_WINDOW_DAYS} hari ke depan",
            status_code=422,
        )


def _is_visit_duplicate(exc: IntegrityError) -> bool:
    return _VISIT_DUP_CONSTRAINT in str(exc) or _VISIT_DUP_CONSTRAINT in str(
        getattr(exc, "orig", "")
    )


def _session_minutes(sesi: str) -> int:
    """Panjang sesi (menit) dari konfigurasi; pagi 180, sore 300."""
    settings = get_settings()
    if sesi == "pagi_siang":
        return settings.session_pagi_siang_minutes
    return settings.session_sore_malam_minutes


async def _check_closure(session: AsyncSession, visit_date: date, sesi: str) -> None:
    """Hari tutup: baris `sesi IS NULL` = seharian, selain itu sesi tertentu."""
    closure_id = await session.scalar(
        select(ClinicClosure.id).where(
            ClinicClosure.tanggal == visit_date,
            or_(ClinicClosure.sesi.is_(None), ClinicClosure.sesi == sesi),
        )
    )
    if closure_id is not None:
        raise ApiError(code="CLINIC_CLOSED", message=_CLOSED_MESSAGE, status_code=409)


async def _check_quota(
    session: AsyncSession, visit_date: date, sesi: str, service: Service
) -> None:
    """Kuota sesi berbasis durasi layanan (Jira 2.4.2).

    Diterima bila `avg_duration(layanan) <= sisa + toleransi`, dengan
    sisa = panjang sesi - total durasi kunjungan aktif (`antre`/`diperiksa`).

    Wajib dipanggil SETELAH `next_queue_number()`: baris `queue_counters`
    (tanggal, sesi) sudah terkunci, sehingga dua booking bersamaan berjalan
    berurutan dan kuota tidak bisa ditembus. Penolakan melempar ApiError
    sebelum COMMIT, jadi transaksi rollback dan nomor antrean tidak terbakar.
    """
    session_minutes = _session_minutes(sesi)
    if session_minutes <= 0:
        return  # kuota belum dikonfigurasi: lewati validasi

    used = await session.scalar(
        select(func.coalesce(func.sum(Service.avg_duration_minutes), 0))
        .select_from(Visit)
        .join(Service, Service.id == Visit.service_id)
        .where(
            Visit.visit_date == visit_date,
            Visit.sesi == sesi,
            Visit.status.in_(_ACTIVE_STATUSES),
        )
    )
    remaining = session_minutes - int(used or 0)
    tolerance = max(get_settings().session_overflow_tolerance_minutes, 0)
    if service.avg_duration_minutes > remaining + tolerance:
        raise ApiError(code="QUOTA_EXCEEDED", message=_QUOTA_MESSAGE, status_code=409)


async def create_visit(
    session: AsyncSession, user: User, data: VisitCreate
) -> tuple[Visit, Service]:
    """Booking. Validasi dulu (read), lalu nomor+INSERT+COMMIT dalam satu tx."""
    # 1. Pasien harus milik akun yang login (selain itu 404, kontrak)
    patient = await session.get(Patient, data.patient_id)
    if (
        patient is None
        or patient.deleted_at is not None
        or patient.merged_into_id is not None
        or patient.user_id != user.id
    ):
        raise ApiError(code="NOT_FOUND", message="Pasien tidak ditemukan", status_code=404)

    # 2. Layanan harus ada
    service = await session.get(Service, data.service_id)
    if service is None:
        raise ApiError(code="NOT_FOUND", message="Layanan tidak ditemukan", status_code=404)

    # 3. Jendela tanggal
    _validate_booking_window(data.visit_date)

    # 4. Hari tutup (clinic_closures): seharian atau sesi tertentu
    await _check_closure(session, data.visit_date, data.sesi)

    # 5. Duplikat aktif (bukan batal) — cek dulu agar nomor antrean tidak terbakar
    duplicate = await session.scalar(
        select(Visit.id).where(
            Visit.patient_id == data.patient_id,
            Visit.visit_date == data.visit_date,
            Visit.service_id == data.service_id,
            Visit.status != "batal",
        )
    )
    if duplicate is not None:
        raise ApiError(code="VISIT_DUPLICATE", message=_DUPLICATE_MESSAGE, status_code=409)

    # 6. Transaksi pendek: nomor antrean (mengunci counter) + cek kuota +
    #    insert + commit. Penolakan kuota me-rollback nomor sekaligus.
    queue_number = await session.scalar(
        text("SELECT next_queue_number(:d, CAST(:s AS visit_session))").bindparams(
            d=data.visit_date, s=data.sesi
        )
    )
    await _check_quota(session, data.visit_date, data.sesi, service)
    visit = Visit(
        patient_id=data.patient_id,
        service_id=service.id,
        visit_date=data.visit_date,
        sesi=data.sesi,
        queue_number=queue_number,
        status="antre",
        keluhan=data.keluhan,
        registered_by=user.id,
    )
    session.add(visit)
    try:
        await session.commit()
    except IntegrityError as exc:
        # Race dua request duplikat bersamaan; unique index menahan.
        # Rollback tx juga mengembalikan counter, nomor tidak terbakar.
        if _is_visit_duplicate(exc):
            raise ApiError(
                code="VISIT_DUPLICATE", message=_DUPLICATE_MESSAGE, status_code=409
            ) from exc
        raise
    await session.refresh(visit)
    return visit, service
