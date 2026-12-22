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

import uuid
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import func, or_, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.errors import ApiError
from app.models import ClinicClosure, Patient, Service, User, Visit
from app.schemas.visit import VisitCreate, WalkInCreate

_BOOKING_WINDOW_DAYS = 7
_DUPLICATE_MESSAGE = "Pasien sudah terdaftar pada layanan ini di tanggal tersebut"
_PERSALINAN_KODE = "IBU_BERSALIN"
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


def _visit_not_found() -> ApiError:
    return ApiError(code="NOT_FOUND", message="Kunjungan tidak ditemukan", status_code=404)


def _is_visit_duplicate(exc: IntegrityError) -> bool:
    return _VISIT_DUP_CONSTRAINT in str(exc) or _VISIT_DUP_CONSTRAINT in str(
        getattr(exc, "orig", "")
    )


def _session_minutes(sesi: str) -> int:
    """Panjang sesi (menit) dari konfigurasi; pagi 180, sore 240."""
    settings = get_settings()
    if sesi == "pagi_siang":
        return settings.session_pagi_siang_minutes
    return settings.session_sore_malam_minutes


def _perkiraan_dipanggil(
    visit_date: date, sesi: str, estimasi_menit: int, *, now: datetime | None = None
) -> datetime:
    """Jam perkiraan dipanggil (kontrak 6.4): `max(sekarang, awal sesi) + estimasi`.

    Tanpa batas awal sesi, booking malam untuk sesi besok dijawab dengan jam
    saat mendaftar. `now` bisa diinjeksi untuk test.
    """
    settings = get_settings()
    tz = ZoneInfo(settings.timezone)
    if now is None:
        now = datetime.now(tz)
    jam_mulai = (
        settings.session_pagi_siang_start
        if sesi == "pagi_siang"
        else settings.session_sore_malam_start
    )
    mulai = datetime.combine(visit_date, jam_mulai, tzinfo=tz)
    return (max(now, mulai) + timedelta(minutes=estimasi_menit)).replace(microsecond=0)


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

    Layanan berdurasi 0 menit (`IBU_BERSALIN`) selalu lolos: persalinan tidak
    boleh tertahan kuota, dan tanpa guard ini sisa negatif (saat toleransi
    terisi) akan menolaknya.
    """
    session_minutes = _session_minutes(sesi)
    if session_minutes <= 0:
        return  # kuota belum dikonfigurasi: lewati validasi

    if service.avg_duration_minutes <= 0:
        return  # layanan tanpa durasi (persalinan) tidak memakai kuota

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


def _current_sesi(now: datetime) -> str:
    """Sesi berjalan untuk walk-in: pagi bila sebelum pukul 12:00, selain itu sore."""
    return "pagi_siang" if now.hour < 12 else "sore_malam"


async def create_walk_in(
    session: AsyncSession, user: User, data: WalkInCreate
) -> tuple[Visit, Service]:
    """Pendaftaran darurat persalinan oleh bidan (kontrak 6.8).

    - Layanan tetap `IBU_BERSALIN` (tidak bisa dipilih lain).
    - Tanggal = hari ini, sesi = sesi berjalan.
    - Status langsung `diperiksa` (`started_at` = sekarang).
    - Hari tutup, kuota, dan jendela tanggal tidak berlaku (darurat).
    - Nomor antrean tetap dari `next_queue_number()`, tanpa prioritas.
    """
    if user.role != "bidan":
        raise ApiError(
            code="FORBIDDEN",
            message="Role tidak diizinkan untuk endpoint ini",
            status_code=403,
        )

    service = await session.scalar(
        select(Service).where(Service.kode == _PERSALINAN_KODE)
    )
    if service is None:
        raise ApiError(code="NOT_FOUND", message="Layanan tidak ditemukan", status_code=404)

    patient = await session.get(Patient, data.patient_id)
    if (
        patient is None
        or patient.deleted_at is not None
        or patient.merged_into_id is not None
    ):
        raise ApiError(code="NOT_FOUND", message="Pasien tidak ditemukan", status_code=404)

    now = datetime.now(ZoneInfo(get_settings().timezone))
    visit_date = now.date()
    sesi = _current_sesi(now)

    duplicate = await session.scalar(
        select(Visit.id).where(
            Visit.patient_id == data.patient_id,
            Visit.visit_date == visit_date,
            Visit.service_id == service.id,
            Visit.status != "batal",
        )
    )
    if duplicate is not None:
        raise ApiError(code="VISIT_DUPLICATE", message=_DUPLICATE_MESSAGE, status_code=409)

    queue_number = await session.scalar(
        text("SELECT next_queue_number(:d, CAST(:s AS visit_session))").bindparams(
            d=visit_date, s=sesi
        )
    )
    visit = Visit(
        patient_id=patient.id,
        service_id=service.id,
        visit_date=visit_date,
        sesi=sesi,
        queue_number=queue_number,
        status="diperiksa",
        keluhan=data.keluhan,
        registered_by=user.id,
        started_at=now,
    )
    session.add(visit)
    try:
        await session.commit()
    except IntegrityError as exc:
        if _is_visit_duplicate(exc):
            raise ApiError(
                code="VISIT_DUPLICATE", message=_DUPLICATE_MESSAGE, status_code=409
            ) from exc
        raise
    await session.refresh(visit)
    return visit, service


# Status yang boleh dibatalkan per role (kontrak 6.5).
_CANCELLABLE = {
    "pasien": ("antre",),
    "bidan": ("antre", "diperiksa"),
}


def _not_cancellable() -> ApiError:
    return ApiError(
        code="VISIT_NOT_CANCELLABLE",
        message="Kunjungan ini tidak bisa dibatalkan pada status sekarang",
        status_code=409,
    )


async def get_visit_detail_context(
    session: AsyncSession, visit: Visit
) -> tuple[Patient, Service]:
    """Pasien & layanan untuk menyusun Kunjungan detail (tanpa relationship)."""
    patient = await session.get(Patient, visit.patient_id)
    service = await session.get(Service, visit.service_id)
    return patient, service


def visit_detail(visit: Visit, patient: Patient, service: Service) -> dict:
    """Bentuk Kunjungan detail sesuai kontrak §2/§6.3 (dipakai router)."""
    return {
        "id": visit.id,
        "patient": {
            "id": patient.id,
            "no_rm": patient.no_rm,
            "nama_lengkap": patient.nama_lengkap,
        },
        "service": {"id": service.id, "nama": service.nama},
        "visit_date": visit.visit_date,
        "sesi": visit.sesi,
        "queue_number": visit.queue_number,
        "status": visit.status,
        "keluhan": visit.keluhan,
        "registered_at": visit.registered_at,
        "started_at": visit.started_at,
        "finished_at": visit.finished_at,
    }


async def cancel_visit(session: AsyncSession, user: User, visit_id: uuid.UUID) -> Visit:
    """Batalkan kunjungan (kontrak 6.5).

    - Pasien hanya pemilik dan hanya saat `antre`; milik orang lain 404.
    - Bidan boleh saat `antre` atau `diperiksa`.
    - Selain itu 409 VISIT_NOT_CANCELLABLE.

    Nomor antrean tidak dikembalikan ke counter (gap), dan kuota sesi otomatis
    terbebas karena perhitungan kuota hanya menjumlah status aktif.
    """
    allowed = _CANCELLABLE.get(user.role)
    visit = await session.get(Visit, visit_id)
    if visit is None:
        raise _visit_not_found()
    if user.role == "pasien":
        patient = await session.get(Patient, visit.patient_id)
        if patient is None or patient.user_id != user.id:
            raise _visit_not_found()
    if allowed is None:
        raise ApiError(
            code="FORBIDDEN",
            message="Role ini tidak bisa membatalkan kunjungan",
            status_code=403,
        )

    # UPDATE bersyarat: dua request cancel bersamaan tidak dua-duanya sukses.
    result = await session.execute(
        update(Visit)
        .where(Visit.id == visit_id, Visit.status.in_(allowed))
        .values(status="batal", updated_at=func.now())
    )
    if result.rowcount == 0:
        await session.rollback()
        raise _not_cancellable()
    await session.commit()
    await session.refresh(visit)
    return visit


async def get_estimation(
    session: AsyncSession, user: User, visit_id: uuid.UUID
) -> dict:
    """Estimasi waktu tunggu (kontrak 6.4) dari view `v_queue_estimation`.

    - `antrean_di_depan`: jumlah kunjungan `antre`/`diperiksa` dengan nomor
      lebih kecil di tanggal + sesi yang sama.
    - `estimasi_menit`: jumlah `avg_duration_minutes` kunjungan tersebut
      (pasien yang sedang `diperiksa` dihitung penuh, sesuai kontrak).
    - `perkiraan_dipanggil`: `max(sekarang, awal sesi) + estimasi_menit`, jadi
      booking sebelum klinik buka dijawab dengan jam buka sesi, bukan jam daftar.

    Akses: pemilik (pasien) atau bidan. Data milik akun lain 404, dan
    kunjungan yang sudah `selesai`/`batal` juga 404.
    """
    visit = await session.get(Visit, visit_id)
    if visit is None:
        raise _visit_not_found()
    if user.role == "pasien":
        patient = await session.get(Patient, visit.patient_id)
        if patient is None or patient.user_id != user.id:
            raise _visit_not_found()
    if visit.status not in _ACTIVE_STATUSES:
        # Kontrak: 404 jika sudah bukan `antre`/`diperiksa`
        raise _visit_not_found()

    row = (
        await session.execute(
            text(
                """
                SELECT antrean_di_depan, estimasi_menit
                FROM v_queue_estimation
                WHERE visit_id = :vid
                """
            ).bindparams(vid=visit_id)
        )
    ).mappings().first()
    if row is None:
        raise _visit_not_found()

    estimasi_menit = int(row["estimasi_menit"] or 0)
    dipanggil = _perkiraan_dipanggil(visit.visit_date, visit.sesi, estimasi_menit)
    return {
        "visit_id": visit.id,
        "queue_number": visit.queue_number,
        "sesi": visit.sesi,
        "status": visit.status,
        "antrean_di_depan": int(row["antrean_di_depan"] or 0),
        "estimasi_menit": estimasi_menit,
        "perkiraan_dipanggil": dipanggil,
    }


async def list_visits(
    session: AsyncSession,
    user: User,
    *,
    patient_id: uuid.UUID | None = None,
    status: str | None = None,
    visit_date: date | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    limit: int = 20,
    offset: int = 0,
) -> tuple[list[dict], int]:
    """Daftar kunjungan (kontrak 6.2).

    - Pasien hanya melihat kunjungan dari profil miliknya. `patient_id` yang
      bukan miliknya -> 404 (kontrak §1: data milik orang lain = 404).
    - Bidan melihat semua kunjungan.

    Mengembalikan (items, total); item sudah berbentuk Kunjungan ringkas.
    """
    stmt = (
        select(Visit, Patient, Service)
        .join(Patient, Patient.id == Visit.patient_id)
        .join(Service, Service.id == Visit.service_id)
    )

    if user.role == "pasien":
        if patient_id is not None:
            # Validasi kepemilikan lebih dulu agar 404, bukan list kosong
            owned = await session.scalar(
                select(Patient.id).where(
                    Patient.id == patient_id, Patient.user_id == user.id
                )
            )
            if owned is None:
                raise ApiError(
                    code="NOT_FOUND", message="Pasien tidak ditemukan", status_code=404
                )
            stmt = stmt.where(Visit.patient_id == patient_id)
        else:
            stmt = stmt.where(Patient.user_id == user.id)
    elif patient_id is not None:
        stmt = stmt.where(Visit.patient_id == patient_id)

    if status is not None:
        stmt = stmt.where(Visit.status == status)
    if visit_date is not None:
        stmt = stmt.where(Visit.visit_date == visit_date)
    if date_from is not None:
        stmt = stmt.where(Visit.visit_date >= date_from)
    if date_to is not None:
        stmt = stmt.where(Visit.visit_date <= date_to)

    total = await session.scalar(
        select(func.count()).select_from(stmt.order_by(None).subquery())
    )
    rows = (
        await session.execute(
            stmt.order_by(Visit.visit_date.desc(), Visit.sesi, Visit.queue_number)
            .limit(limit)
            .offset(offset)
        )
    ).all()

    items = [
        {
            "id": visit.id,
            "patient": {
                "id": patient.id,
                "no_rm": patient.no_rm,
                "nama_lengkap": patient.nama_lengkap,
            },
            "service": {"id": service.id, "nama": service.nama},
            "visit_date": visit.visit_date,
            "sesi": visit.sesi,
            "queue_number": visit.queue_number,
            "status": visit.status,
        }
        for visit, patient, service in rows
    ]
    return items, int(total or 0)


async def get_visit(session: AsyncSession, user: User, visit_id: uuid.UUID) -> Visit:
    """Detail satu kunjungan (kontrak 6.3).

    Pasien hanya pemilik; bidan boleh semua. Tidak ada / milik akun lain -> 404
    (sengaja sama agar keberadaan data tidak bisa dicek).
    """
    visit = await session.get(Visit, visit_id)
    if visit is None:
        raise _visit_not_found()
    if user.role == "pasien":
        patient = await session.get(Patient, visit.patient_id)
        if patient is None or patient.user_id != user.id:
            raise _visit_not_found()
    return visit


# Alur status yang diizinkan (kontrak 6.6): hanya maju satu langkah.
_STATUS_TRANSITION = {
    "antre": "diperiksa",
    "diperiksa": "selesai",
}


def _invalid_transition(current: str, target: str) -> ApiError:
    return ApiError(
        code="INVALID_STATUS_TRANSITION",
        message=(
            f"Status tidak bisa diubah dari '{current}' ke '{target}'. "
            "Alur: antre -> diperiksa -> selesai"
        ),
        status_code=409,
    )


async def update_status(
    session: AsyncSession, user: User, visit_id: uuid.UUID, target: str
) -> Visit:
    """Ubah status kunjungan (kontrak 6.6). Bidan saja.

    Alur ketat `antre -> diperiksa -> selesai`. `diperiksa` mengisi
    `started_at`, `selesai` mengisi `finished_at`. Selain alur itu 409
    `INVALID_STATUS_TRANSITION`. Pembatalan lewat endpoint `/cancel`.

    UPDATE bersyarat (`WHERE status = <harus>`) agar dua request bersamaan
    tidak sama-sama berhasil (mis. dua kali `diperiksa`).
    """
    if user.role != "bidan":
        raise ApiError(
            code="FORBIDDEN",
            message="Hanya bidan yang bisa mengubah status kunjungan",
            status_code=403,
        )

    visit = await session.get(Visit, visit_id)
    if visit is None:
        raise _visit_not_found()

    if _STATUS_TRANSITION.get(visit.status) != target:
        raise _invalid_transition(visit.status, target)

    values: dict = {"status": target, "updated_at": func.now()}
    if target == "diperiksa":
        values["started_at"] = func.now()
    else:  # selesai
        values["finished_at"] = func.now()

    result = await session.execute(
        update(Visit)
        .where(Visit.id == visit_id, Visit.status == visit.status)
        .values(**values)
    )
    if result.rowcount == 0:
        # Status berubah di antara SELECT dan UPDATE (request lain menang)
        await session.rollback()
        await session.refresh(visit)
        raise _invalid_transition(visit.status, target)

    await session.commit()
    await session.refresh(visit)
    return visit


async def get_queue(
    session: AsyncSession, visit_date: date, sesi: str
) -> dict:
    """Antrian aktif satu tanggal + sesi (kontrak 6.7).

    - `sedang_diperiksa`: kunjungan berstatus `diperiksa` (maksimal satu;
      bila ada lebih dari satu karena data lama, diambil nomor terkecil).
    - `items`: kunjungan berstatus `antre`, urut nomor antrean, lengkap dengan
      `estimasi_menit` dari view `v_queue_estimation` (0 bila tidak ada di depan).

    Tidak menyertakan kunjungan `selesai`/`batal`.
    """
    rows = (
        await session.execute(
            select(Visit, Patient, Service)
            .join(Patient, Patient.id == Visit.patient_id)
            .join(Service, Service.id == Visit.service_id)
            .where(
                Visit.visit_date == visit_date,
                Visit.sesi == sesi,
                Visit.status.in_(_ACTIVE_STATUSES),
            )
            .order_by(Visit.queue_number)
        )
    ).all()

    estimasi = {
        row.visit_id: int(row.estimasi_menit or 0)
        for row in (
            await session.execute(
                text(
                    """
                    SELECT visit_id, estimasi_menit
                    FROM v_queue_estimation
                    WHERE visit_date = :d AND sesi = CAST(:s AS visit_session)
                    """
                ).bindparams(d=visit_date, s=sesi)
            )
        ).mappings()
    }

    sedang_diperiksa = None
    items: list[dict] = []
    for visit, patient, service in rows:
        patient_ref = {
            "id": patient.id,
            "no_rm": patient.no_rm,
            "nama_lengkap": patient.nama_lengkap,
        }
        service_ref = {"id": service.id, "nama": service.nama}
        if visit.status == "diperiksa":
            if sedang_diperiksa is None:
                sedang_diperiksa = {
                    "visit_id": visit.id,
                    "queue_number": visit.queue_number,
                    "patient": patient_ref,
                    "service": service_ref,
                }
            continue
        items.append(
            {
                "visit_id": visit.id,
                "queue_number": visit.queue_number,
                "patient": patient_ref,
                "service": service_ref,
                "status": visit.status,
                "keluhan": visit.keluhan,
                "estimasi_menit": estimasi.get(visit.id, 0),
            }
        )

    return {
        "visit_date": visit_date,
        "sesi": sesi,
        "sedang_diperiksa": sedang_diperiksa,
        "items": items,
    }
