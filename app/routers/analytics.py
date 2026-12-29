"""Router analitik rule-based (kontrak 8.x)."""

from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query

from app.core.security import require_role
from app.db import SessionDep
from app.models import User
from app.schemas.analytics import (
    BreakdownResponse,
    ClusteringResponse,
    InsightProfilResponse,
    InsightResponse,
    MedicineUsageResponse,
    PatientVisitDistribution,
    ScheduledPatientsResponse,
    SummaryResponse,
    TrendResponse,
)
from app.schemas.common import FORBIDDEN, UNAUTHORIZED, VALIDATION
from app.services import analytics_service

BidanOnly = Annotated[User, Depends(require_role("bidan"))]

router = APIRouter(tags=["analitik"])


@router.get(
    "/analytics/clustering",
    response_model=ClusteringResponse,
    summary="Profil usia pasien (rule-based)",
    responses={401: UNAUTHORIZED, 403: FORBIDDEN, 422: VALIDATION},
)
async def get_clustering(
    session: SessionDep,
    user: BidanOnly,
    date_from: Annotated[date | None, Query()] = None,
    date_to: Annotated[date | None, Query()] = None,
) -> ClusteringResponse:
    """Distribusi kunjungan per segmen usia (kontrak 8.x, hanya bidan).

    Rule-based: **Bayi** (< 12 bulan), **Anak** (12 bulan – < 14 tahun),
    **Dewasa** (>= 14 tahun). Dihitung saat request, bukan job terjadwal.

    - Tanpa `date_from`/`date_to` = seluruh riwayat.
    - Untuk 30 hari terakhir, kirim rentangnya sendiri
      (mis. `date_from=2026-11-29&date_to=2026-12-28`).
    - Kunjungan `batal` tidak dihitung.
    - Tiap segmen menyertakan `layanan_top3`; `terbanyak` = Profil Usia Dominan.
    """
    data = await analytics_service.clustering_usia(session, date_from, date_to)
    return ClusteringResponse(**data)


@router.get(
    "/patient-visit-distribution",
    response_model=PatientVisitDistribution,
    summary="Sebaran kunjungan per bulan dan per hari",
    responses={401: UNAUTHORIZED, 403: FORBIDDEN, 422: VALIDATION},
)
async def get_visit_distribution(
    session: SessionDep,
    user: BidanOnly,
    year: Annotated[int | None, Query(ge=2000, le=2100)] = None,
    timezone: Annotated[str | None, Query(max_length=64)] = None,
    normal_band_method: Annotated[
        Literal["stddev", "iqr", "poisson"], Query()
    ] = "stddev",
) -> PatientVisitDistribution:
    """Sebaran kunjungan bulanan + rata-rata harian (khusus bidan).

    - `year` default tahun berjalan menurut `timezone` (default zona aplikasi).
    - `timezone` hanya memengaruhi penentuan "hari ini"; `visit_date` bertipe
      tanggal, bukan timestamp.
    - `normal_band_method`: `stddev` (default), `iqr`, atau `poisson`; rentang
      normal dihitung dari 12 nilai bulanan tahun yang diminta.
    - Rata-rata harian memakai hari yang sudah berjalan; hari tutup seharian
      (`clinic_closures` dengan `sesi` NULL) tidak dihitung sebagai hari
      berjalan. Tahun depan: rata-rata 0.
    - `poisson_pmf` adalah kurva teoretis dari `average_per_day`.
    """
    data = await analytics_service.visit_distribution(
        session,
        year=year,
        timezone=timezone,
        normal_band_method=normal_band_method,
    )
    return PatientVisitDistribution(**data)


@router.get(
    "/analytics/scheduled-patients",
    response_model=ScheduledPatientsResponse,
    summary="Pasien terjadwal (jatuh tempo)",
    responses={401: UNAUTHORIZED, 403: FORBIDDEN, 422: VALIDATION},
)
async def get_scheduled_patients(
    session: SessionDep,
    user: BidanOnly,
    week_start: Annotated[date | None, Query()] = None,
) -> ScheduledPatientsResponse:
    """Pasien berulang yang jatuh tempo pada satu minggu (khusus bidan).

    - Minggu = **Senin–Minggu** (ISO) menurut zona aplikasi.
    - Tanpa `week_start` = minggu berjalan; tanggal apa pun akan dipotong ke
      Senin pada minggu tersebut.
    - Sumber: rekam medis terbaru per pasien + layanan dengan
      `is_recurring = true` dan `next_control_date` di minggu itu.
    - Pasien yang sudah terlewat tetap tampil (`hari_lagi` negatif).
    - Urut tanggal kontrol, lalu nama pasien.
    """
    data = await analytics_service.scheduled_patients(session, week_start)
    return ScheduledPatientsResponse(**data)


@router.get(
    "/analytics/medicines",
    response_model=MedicineUsageResponse,
    summary="Pemakaian obat terbanyak",
    responses={401: UNAUTHORIZED, 403: FORBIDDEN, 422: VALIDATION},
)
async def get_medicine_usage(
    session: SessionDep,
    user: BidanOnly,
    limit: Annotated[int, Query(ge=1, le=20)] = 6,
    date_from: Annotated[date | None, Query()] = None,
    date_to: Annotated[date | None, Query()] = None,
) -> MedicineUsageResponse:
    """Obat yang paling sering diberikan pada rekam medis (khusus bidan).

    - `jumlah` = banyaknya kunjungan/rekam medis yang mencantumkan obat itu,
      bukan total kuantitas.
    - Pengelompokan tanpa beda huruf besar/kecil; ejaan yang ditampilkan adalah
      yang paling sering dipakai.
    - `limit` default 6 (maks 20); filter tanggal opsional berbasis
      `visits.visit_date`.
    """
    data = await analytics_service.medicine_usage(
        session, limit=limit, date_from=date_from, date_to=date_to
    )
    return MedicineUsageResponse(**data)


@router.get(
    "/analytics/summary",
    response_model=SummaryResponse,
    summary="Ringkasan angka dashboard",
    responses={401: UNAUTHORIZED, 403: FORBIDDEN, 422: VALIDATION},
)
async def get_summary(
    session: SessionDep,
    user: BidanOnly,
    date_from: Annotated[date | None, Query()] = None,
    date_to: Annotated[date | None, Query()] = None,
) -> SummaryResponse:
    """Angka ringkasan satu periode (khusus bidan).

    - Tanpa parameter = 30 hari terakhir (termasuk hari ini, zona aplikasi).
    - `total_kunjungan` termasuk `batal`; `selesai`/`batal` dirinci terpisah.
    - `pasien_baru` = kunjungan pertamanya (bukan `batal`) jatuh di periode itu.
    - `rata_kunjungan_per_hari` = total / jumlah hari periode.
    """
    data = await analytics_service.dashboard_summary(
        session, date_from=date_from, date_to=date_to
    )
    return SummaryResponse(**data)


@router.get(
    "/analytics/trend",
    response_model=TrendResponse,
    summary="Tren kunjungan per hari/minggu/bulan",
    responses={401: UNAUTHORIZED, 403: FORBIDDEN, 422: VALIDATION},
)
async def get_trend(
    session: SessionDep,
    user: BidanOnly,
    date_from: Annotated[date | None, Query()] = None,
    date_to: Annotated[date | None, Query()] = None,
    interval: Annotated[Literal["day", "week", "month"], Query()] = "day",
    service_id: Annotated[int | None, Query(ge=1, le=32767)] = None,
    sesi: Annotated[Literal["pagi_siang", "sore_malam"] | None, Query()] = None,
) -> TrendResponse:
    """Deret jumlah kunjungan untuk grafik tren (khusus bidan).

    - Tanpa parameter tanggal = 30 hari terakhir; `interval` default `day`.
    - Bucket kosong tetap muncul dengan `total: 0` supaya grafik tidak bolong.
    - `tanggal` = awal bucket: tanggal itu (day), Senin (week), tanggal 1
      (month).
    - Filter opsional `service_id` (1..32767) dan `sesi`; kunjungan `batal`
      tidak dihitung.
    """
    data = await analytics_service.visit_trend(
        session,
        date_from=date_from,
        date_to=date_to,
        interval=interval,
        service_id=service_id,
        sesi=sesi,
    )
    return TrendResponse(**data)


@router.get(
    "/analytics/breakdown",
    response_model=BreakdownResponse,
    summary="Sebaran kunjungan per layanan, sesi, hari",
    responses={401: UNAUTHORIZED, 403: FORBIDDEN, 422: VALIDATION},
)
async def get_breakdown(
    session: SessionDep,
    user: BidanOnly,
    date_from: Annotated[date | None, Query()] = None,
    date_to: Annotated[date | None, Query()] = None,
) -> BreakdownResponse:
    """Sebaran kunjungan pada satu periode (khusus bidan).

    - Tanpa parameter tanggal = 30 hari terakhir.
    - `per_layanan` hanya layanan yang punya kunjungan, urut jumlah menurun.
    - `per_sesi` selalu berisi `pagi_siang` dan `sore_malam` (bisa 0).
    - `per_hari_minggu` selalu 7 baris, Senin sampai Minggu.
    - Kunjungan `batal` tidak dihitung.
    """
    data = await analytics_service.visit_breakdown(
        session, date_from=date_from, date_to=date_to
    )
    return BreakdownResponse(**data)


@router.get(
    "/analytics/insight/prediksi",
    response_model=InsightResponse,
    summary="Ringkasan LLM: prediksi & operasional",
    responses={401: UNAUTHORIZED, 403: FORBIDDEN, 422: VALIDATION},
)
async def get_insight_prediksi(
    session: SessionDep, user: BidanOnly
) -> InsightResponse:
    """Ringkasan halaman Prediksi & Operasional (khusus bidan).

    Hanya membaca hasil job insight mingguan (Senin 00:00) — **tidak** memanggil
    LLM. `sumber` = `llm` atau `fallback`; belum ada batch -> `generated_at`
    null dan daftar kosong.
    """
    data = await analytics_service.insight_terbaru(session, "prediksi")
    narasi = data["narasi"]
    return InsightResponse(
        generated_at=data["generated_at"],
        sumber=data["sumber"],
        periode=data["periode"],
        ringkasan_prediksi_jatuh_tempo=narasi.get(
            "ringkasan_prediksi_jatuh_tempo", []
        ),
        ringkasan_distribusi_statistik=narasi.get(
            "ringkasan_distribusi_statistik", []
        ),
    )


@router.get(
    "/analytics/insight/profil",
    response_model=InsightProfilResponse,
    summary="Ringkasan LLM: profil pasien & obat",
    responses={401: UNAUTHORIZED, 403: FORBIDDEN, 422: VALIDATION},
)
async def get_insight_profil(
    session: SessionDep, user: BidanOnly
) -> InsightProfilResponse:
    """Ringkasan halaman Profil Pasien & Pola Penyakit (khusus bidan).

    Hanya membaca hasil job insight mingguan; tidak memanggil LLM.
    """
    data = await analytics_service.insight_terbaru(session, "profil")
    narasi = data["narasi"]
    return InsightProfilResponse(
        generated_at=data["generated_at"],
        sumber=data["sumber"],
        periode=data["periode"],
        ringkasan_profil_obat=narasi.get("ringkasan_profil_obat", []),
    )
