"""Analitik rule-based (kontrak 8.x).

Aturan segmen usia mengikuti pembanding paket DS dan sudah diverifikasi
mereproduksi angka artefak (403 / 188 / 1818 pada data latih):
- Bayi   : usia < 12 bulan
- Anak   : 12 bulan <= usia < 14 tahun
- Dewasa : usia >= 14 tahun

Tidak ada model KMeans yang dijalankan di runtime; label dihitung per request
dari `patients.tanggal_lahir` + `visits.visit_date`.
"""

import math
from datetime import date, timedelta

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.errors import ApiError

_SEGMEN_URUT = ("Bayi", "Anak", "Dewasa")

_KASUS_USIA = """
    CASE
        WHEN age(v.visit_date, p.tanggal_lahir) < interval '1 year' THEN 'Bayi'
        WHEN age(v.visit_date, p.tanggal_lahir) < interval '14 years' THEN 'Anak'
        ELSE 'Dewasa'
    END
"""


def _filter_sql(date_from: date | None, date_to: date | None) -> tuple[str, dict]:
    kondisi = ["v.status <> 'batal'"]
    param: dict = {}
    if date_from is not None:
        kondisi.append("v.visit_date >= :dari")
        param["dari"] = date_from
    if date_to is not None:
        kondisi.append("v.visit_date <= :sampai")
        param["sampai"] = date_to
    return " AND ".join(kondisi), param


async def clustering_usia(
    session: AsyncSession, date_from: date | None, date_to: date | None
) -> dict:
    """Distribusi kunjungan per segmen usia + top-3 layanan tiap segmen.

    Tanpa filter tanggal = seluruh riwayat. Kunjungan `batal` tidak dihitung.
    """
    where, param = _filter_sql(date_from, date_to)

    total_per_segmen = (
        await session.execute(
            text(
                f"""
                SELECT {_KASUS_USIA} AS segmen, count(*)::int AS jumlah
                FROM visits v
                JOIN patients p ON p.id = v.patient_id
                WHERE {where}
                GROUP BY segmen
                """
            ).bindparams(**param)
        )
    ).mappings().all()
    jumlah_segmen = {row["segmen"]: row["jumlah"] for row in total_per_segmen}
    total = sum(jumlah_segmen.values())

    top3 = (
        await session.execute(
            text(
                f"""
                WITH data AS (
                    SELECT {_KASUS_USIA} AS segmen, v.service_id
                    FROM visits v
                    JOIN patients p ON p.id = v.patient_id
                    WHERE {where}
                ), hitung AS (
                    SELECT segmen, s.kode, s.nama, count(*)::int AS jumlah
                    FROM data
                    JOIN services s ON s.id = data.service_id
                    GROUP BY segmen, s.kode, s.nama
                ), ranking AS (
                    SELECT segmen, kode, nama, jumlah,
                           row_number() OVER (
                               PARTITION BY segmen ORDER BY jumlah DESC, kode
                           ) AS rn
                    FROM hitung
                )
                SELECT segmen, kode, nama, jumlah
                FROM ranking
                WHERE rn <= 3
                ORDER BY segmen, rn
                """
            ).bindparams(**param)
        )
    ).mappings().all()

    top_per_segmen: dict[str, list[dict]] = {s: [] for s in _SEGMEN_URUT}
    for row in top3:
        top_per_segmen.setdefault(row["segmen"], []).append(
            {"kode": row["kode"], "nama": row["nama"], "jumlah": row["jumlah"]}
        )

    def persen(jumlah: int) -> float:
        return round(jumlah / total * 100, 2) if total else 0.0

    segmen = [
        {
            "segmen": nama,
            "jumlah_kunjungan": jumlah_segmen.get(nama, 0),
            "persentase": persen(jumlah_segmen.get(nama, 0)),
            "layanan_top3": top_per_segmen[nama],
        }
        for nama in _SEGMEN_URUT
    ]

    terbanyak = None
    if total:
        juara = max(segmen, key=lambda s: s["jumlah_kunjungan"])
        terbanyak = {
            "segmen": juara["segmen"],
            "jumlah_kunjungan": juara["jumlah_kunjungan"],
            "persentase": juara["persentase"],
        }

    return {
        "periode": {"dari": date_from, "sampai": date_to},
        "total_kunjungan": total,
        "terbanyak": terbanyak,
        "segmen": segmen,
    }


# ---------- Sebaran kunjungan per bulan & hari (rule-based) ----------

_BULAN = (
    "Jan", "Feb", "Mar", "Apr", "Mei", "Jun",
    "Jul", "Agu", "Sep", "Okt", "Nov", "Des",
)
_HARI = (
    (1, "Sen", "Mon"),
    (2, "Sel", "Tue"),
    (3, "Rab", "Wed"),
    (4, "Kam", "Thu"),
    (5, "Jum", "Fri"),
    (6, "Sab", "Sat"),
    (7, "Min", "Sun"),
)
_METODE_BAND = ("stddev", "iqr", "poisson")


def _persentil(nilai: list[int], p: float) -> float:
    """Persentil interpolasi linear (metode sama dengan numpy default)."""
    urut = sorted(nilai)
    posisi = (len(urut) - 1) * p
    bawah = int(posisi)
    atas = min(bawah + 1, len(urut) - 1)
    return float(urut[bawah] + (urut[atas] - urut[bawah]) * (posisi - bawah))


def _band_bulanan(visits: list[int], metode: str) -> tuple[float, float]:
    """Rentang normal dari 12 nilai bulanan (selalu ada, tidak mungkin NaN)."""
    rata = sum(visits) / len(visits)
    if metode == "iqr":
        bawah, atas = _persentil(visits, 0.25), _persentil(visits, 0.75)
    elif metode == "poisson":
        sebar = 1.96 * (rata**0.5)
        bawah, atas = rata - sebar, rata + sebar
    else:  # stddev (populasi 12 bulan)
        varian = sum((x - rata) ** 2 for x in visits) / len(visits)
        sebar = varian**0.5
        bawah, atas = rata - sebar, rata + sebar
    return round(max(bawah, 0.0), 2), round(max(atas, 0.0), 2)


def _poisson_pmf(lam: float) -> list[dict]:
    """PMF Poisson untuk k=0..batas; batas mengikuti lambda agar ekor tertutup."""
    batas = min(max(10, int(lam + 4 * (lam**0.5)) + 1), 100)
    if lam <= 0:
        return [{"k": 0, "probability": 1.0}] + [
            {"k": k, "probability": 0.0} for k in range(1, batas + 1)
        ]
    return [
        {
            "k": k,
            "probability": round(
                math.exp(-lam + k * math.log(lam) - math.lgamma(k + 1)), 6
            ),
        }
        for k in range(batas + 1)
    ]


def _resolve_timezone(nama: str | None):
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

    dari_settings = get_settings().timezone
    nama = nama or dari_settings
    try:
        return nama, ZoneInfo(nama)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ApiError(
            code="VALIDATION_ERROR",
            message=f"Zona waktu tidak dikenal: {nama}",
            status_code=422,
        ) from exc


async def visit_distribution(
    session: AsyncSession,
    *,
    year: int | None,
    timezone: str | None,
    normal_band_method: str,
) -> dict:
    """Sebaran kunjungan bulanan + rata-rata harian (kontrak analitik).

    - Default tahun = tahun berjalan pada zona `timezone` (default `.env`).
    - Hari yang dihitung hanya sampai hari ini untuk tahun berjalan; tahun depan
      tidak punya hari berjalan sehingga semua rata-rata 0.
    - Hari tutup **seharian** (`clinic_closures.sesi IS NULL`) tidak dihitung
      sebagai hari berjalan, sehingga tidak menurunkan rata-rata.
    - Rentang normal bulanan memakai 12 nilai bulanan tahun yang diminta
      (opsi A), bukan riwayat lintas tahun.
    """
    from datetime import date, datetime

    if normal_band_method not in _METODE_BAND:
        raise ApiError(
            code="VALIDATION_ERROR",
            message="normal_band_method harus stddev, iqr, atau poisson",
            status_code=422,
        )
    nama_zona, tz = _resolve_timezone(timezone)
    hari_ini = datetime.now(tz).date()
    tahun = year or hari_ini.year
    awal = date(tahun, 1, 1)
    if tahun < hari_ini.year:
        akhir = date(tahun, 12, 31)
    elif tahun == hari_ini.year:
        akhir = hari_ini
    else:
        akhir = None

    jumlah_bulan: dict[int, int] = {}
    jumlah_hari_minggu: dict[int, int] = {}
    hari_berjalan = 0
    hari_per_minggu = {d: 0 for d, _, _ in _HARI}

    if akhir is not None:
        param = {"awal": awal, "akhir": akhir}
        for row in (
            await session.execute(
                text(
                    """
                    SELECT extract(month FROM visit_date)::int AS bulan,
                           count(*)::int AS jumlah
                    FROM visits
                    WHERE status <> 'batal'
                      AND visit_date BETWEEN :awal AND :akhir
                    GROUP BY 1
                    """
                ).bindparams(**param)
            )
        ).mappings():
            jumlah_bulan[row["bulan"]] = row["jumlah"]
        for row in (
            await session.execute(
                text(
                    """
                    SELECT extract(isodow FROM visit_date)::int AS dow,
                           count(*)::int AS jumlah
                    FROM visits
                    WHERE status <> 'batal'
                      AND visit_date BETWEEN :awal AND :akhir
                    GROUP BY 1
                    """
                ).bindparams(**param)
            )
        ).mappings():
            jumlah_hari_minggu[row["dow"]] = row["jumlah"]

        libur = {
            row[0]
            for row in (
                await session.execute(
                    text(
                        """
                        SELECT tanggal FROM clinic_closures
                        WHERE sesi IS NULL
                          AND tanggal BETWEEN :awal AND :akhir
                        """
                    ).bindparams(**param)
                )
            ).all()
        }
        tanggal = awal
        while tanggal <= akhir:
            if tanggal not in libur:
                hari_berjalan += 1
                hari_per_minggu[tanggal.isoweekday()] += 1
            tanggal += timedelta(days=1)

    total = sum(jumlah_bulan.values())
    monthly_visits = [jumlah_bulan.get(b, 0) for b in range(1, 13)]
    bawah, atas = _band_bulanan(monthly_visits, normal_band_method)
    rata_harian = round(total / hari_berjalan, 2) if hari_berjalan else 0.0

    return {
        "year": tahun,
        "timezone": nama_zona,
        "monthly": [
            {
                "month": b,
                "label": _BULAN[b - 1],
                "visits": monthly_visits[b - 1],
                "normal_min": bawah,
                "normal_max": atas,
            }
            for b in range(1, 13)
        ],
        "daily_poisson": {
            "average_per_day": rata_harian,
            "unit": "pasien/hari",
            "by_weekday": [
                {
                    "weekday": dow,
                    "label": label,
                    "label_en": label_en,
                    "average_visits": (
                        round(jumlah_hari_minggu.get(dow, 0) / hari_per_minggu[dow], 2)
                        if hari_per_minggu[dow]
                        else 0.0
                    ),
                }
                for dow, label, label_en in _HARI
            ],
            "poisson_pmf": _poisson_pmf(rata_harian),
        },
    }


def _awal_minggu(tanggal: date) -> date:
    """Senin pada minggu yang memuat `tanggal` (ISO)."""
    return tanggal - timedelta(days=tanggal.weekday())


async def scheduled_patients(session: AsyncSession, week_start: date | None) -> dict:
    """Pasien berulang yang jatuh tempo pada satu minggu (Senin–Minggu).

    - Jadwal = rekam medis **terbaru per pasien + layanan** dengan
      `is_recurring = true` dan `next_control_date` terisi. Rekam lama yang
      sudah digantikan rekam baru tidak muncul.
    - Yang sudah terlewat tetap tampil selama masih di minggu itu
      (`hari_lagi` negatif).
    """
    from datetime import datetime
    from zoneinfo import ZoneInfo

    hari_ini = datetime.now(ZoneInfo(get_settings().timezone)).date()
    awal = _awal_minggu(week_start or hari_ini)
    akhir = awal + timedelta(days=6)

    rows = (
        await session.execute(
            text(
                """
                WITH terbaru AS (
                    SELECT DISTINCT ON (v.patient_id, v.service_id)
                           v.patient_id, v.service_id, m.next_control_date
                    FROM medical_records m
                    JOIN visits v ON v.id = m.visit_id
                    WHERE m.is_recurring
                      AND m.next_control_date IS NOT NULL
                    ORDER BY v.patient_id, v.service_id,
                             m.created_at DESC, m.id DESC
                )
                SELECT t.next_control_date,
                       p.id AS patient_id, p.no_rm, p.nama_lengkap,
                       s.id AS service_id, s.kode, s.nama
                FROM terbaru t
                JOIN patients p ON p.id = t.patient_id
                JOIN services s ON s.id = t.service_id
                WHERE t.next_control_date BETWEEN :awal AND :akhir
                  AND p.deleted_at IS NULL
                  AND p.merged_into_id IS NULL
                ORDER BY t.next_control_date, p.nama_lengkap
                """
            ).bindparams(awal=awal, akhir=akhir)
        )
    ).mappings().all()

    items = [
        {
            "patient": {
                "id": row["patient_id"],
                "no_rm": row["no_rm"],
                "nama_lengkap": row["nama_lengkap"],
            },
            "service": {
                "id": row["service_id"],
                "kode": row["kode"],
                "nama": row["nama"],
            },
            "next_control_date": row["next_control_date"],
            "hari_lagi": (row["next_control_date"] - hari_ini).days,
        }
        for row in rows
    ]
    return {
        "week_start": awal,
        "week_end": akhir,
        "total": len(items),
        "items": items,
    }


async def medicine_usage(
    session: AsyncSession,
    *,
    limit: int,
    date_from: date | None,
    date_to: date | None,
) -> dict:
    """Obat yang paling sering diberikan (kontrak analitik).

    `jumlah` = banyaknya rekam medis/kunjungan yang mencantumkan obat itu
    (bukan total kuantitas). Pengelompokan tanpa beda huruf besar/kecil;
    ejaan yang ditampilkan = yang paling sering muncul.
    """
    where, param = _filter_sql(date_from, date_to)
    rows = (
        await session.execute(
            text(
                f"""
                WITH ejaan AS (
                    SELECT lower(btrim(nama)) AS kunci,
                           btrim(nama) AS nama,
                           count(*)::int AS n
                    FROM medical_records m
                    JOIN visits v ON v.id = m.visit_id
                    CROSS JOIN LATERAL jsonb_array_elements_text(m.obat) AS nama
                    WHERE {where}
                    GROUP BY 1, 2
                ), pilih AS (
                    SELECT DISTINCT ON (kunci) kunci, nama, n
                    FROM ejaan
                    ORDER BY kunci, n DESC, nama
                ), total AS (
                    SELECT kunci, sum(n)::int AS jumlah
                    FROM ejaan
                    GROUP BY kunci
                )
                SELECT p.nama, t.jumlah
                FROM pilih p
                JOIN total t USING (kunci)
                ORDER BY t.jumlah DESC, p.nama
                LIMIT :batas
                """
            ).bindparams(batas=limit, **param)
        )
    ).mappings().all()
    return {
        "items": [{"nama": row["nama"], "jumlah": row["jumlah"]} for row in rows]
    }


# ---------- Ringkasan, tren, dan sebaran dashboard (kontrak 8.2–8.4) ----------

_HARI_NAMA = ("senin", "selasa", "rabu", "kamis", "jumat", "sabtu", "minggu")
_SESI = ("pagi_siang", "sore_malam")


def _rentang(date_from: date | None, date_to: date | None) -> tuple[date, date]:
    """Default 30 hari terakhir (termasuk hari ini); rentang terbalik = 422."""
    from datetime import datetime
    from zoneinfo import ZoneInfo

    sampai = date_to or datetime.now(ZoneInfo(get_settings().timezone)).date()
    dari = date_from or sampai - timedelta(days=29)
    if dari > sampai:
        raise ApiError(
            code="VALIDATION_ERROR",
            message="date_from tidak boleh setelah date_to",
            status_code=422,
        )
    return dari, sampai


async def dashboard_summary(
    session: AsyncSession, *, date_from: date | None, date_to: date | None
) -> dict:
    """Angka ringkasan periode (kontrak 8.2).

    - `total_kunjungan` = semua kunjungan, termasuk `batal`.
    - `pasien_unik` = pasien berbeda pada periode itu.
    - `pasien_baru` = pasien yang kunjungan pertamanya (bukan `batal`) jatuh
      pada periode itu.
    - `rata_kunjungan_per_hari` = total / jumlah hari periode (inklusif).
    """
    dari, sampai = _rentang(date_from, date_to)
    param = {"dari": dari, "sampai": sampai}

    row = (
        await session.execute(
            text(
                """
                SELECT count(*)::int AS total,
                       count(*) FILTER (WHERE status = 'selesai')::int AS selesai,
                       count(*) FILTER (WHERE status = 'batal')::int AS batal,
                       count(DISTINCT patient_id)::int AS pasien_unik
                FROM visits
                WHERE visit_date BETWEEN :dari AND :sampai
                """
            ).bindparams(**param)
        )
    ).mappings().one()

    pasien_baru = (
        await session.execute(
            text(
                """
                SELECT count(*)::int FROM (
                    SELECT patient_id, min(visit_date) AS pertama
                    FROM visits
                    WHERE status <> 'batal'
                    GROUP BY patient_id
                ) t
                WHERE t.pertama BETWEEN :dari AND :sampai
                """
            ).bindparams(**param)
        )
    ).scalar_one()

    hari = (sampai - dari).days + 1
    return {
        "periode": {"dari": dari, "sampai": sampai},
        "total_kunjungan": row["total"],
        "selesai": row["selesai"],
        "batal": row["batal"],
        "pasien_unik": row["pasien_unik"],
        "pasien_baru": pasien_baru,
        "rata_kunjungan_per_hari": round(row["total"] / hari, 2),
    }


def _bucket(tanggal: date, interval: str) -> date:
    """Awal bucket: hari itu sendiri, Senin minggunya, atau tanggal 1."""
    if interval == "week":
        return tanggal - timedelta(days=tanggal.weekday())
    if interval == "month":
        return tanggal.replace(day=1)
    return tanggal


async def visit_trend(
    session: AsyncSession,
    *,
    date_from: date | None,
    date_to: date | None,
    interval: str,
    service_id: int | None,
    sesi: str | None,
) -> dict:
    """Tren jumlah kunjungan per hari/minggu/bulan (kontrak 8.3).

    - Kunjungan `batal` tidak dihitung.
    - Bucket tanpa kunjungan tetap muncul dengan `total: 0`.
    - `tanggal` = awal bucket (untuk `week` = Senin, `month` = tanggal 1).
    """
    dari, sampai = _rentang(date_from, date_to)
    kondisi = ["status <> 'batal'", "visit_date BETWEEN :dari AND :sampai"]
    param: dict = {"dari": dari, "sampai": sampai}
    if service_id is not None:
        kondisi.append("service_id = :service_id")
        param["service_id"] = service_id
    if sesi is not None:
        kondisi.append("sesi = CAST(:sesi AS visit_session)")
        param["sesi"] = sesi

    rows = (
        await session.execute(
            text(
                f"""
                SELECT visit_date, count(*)::int AS jumlah
                FROM visits
                WHERE {" AND ".join(kondisi)}
                GROUP BY 1
                """
            ).bindparams(**param)
        )
    ).all()

    hitung: dict[date, int] = {}
    for tanggal, jumlah in rows:
        kunci = _bucket(tanggal, interval)
        hitung[kunci] = hitung.get(kunci, 0) + jumlah

    points = []
    tanggal = _bucket(dari, interval)
    while tanggal <= sampai:
        points.append({"tanggal": tanggal, "total": hitung.get(tanggal, 0)})
        if interval == "week":
            tanggal += timedelta(days=7)
        elif interval == "month":
            tanggal = date(tanggal.year + (tanggal.month == 12), tanggal.month % 12 + 1, 1)
        else:
            tanggal += timedelta(days=1)
    return {"interval": interval, "points": points}


async def visit_breakdown(
    session: AsyncSession, *, date_from: date | None, date_to: date | None
) -> dict:
    """Sebaran kunjungan per layanan, sesi, dan hari minggu (kontrak 8.4).

    Kunjungan `batal` tidak dihitung. `per_sesi` selalu dua baris dan
    `per_hari_minggu` selalu tujuh baris (Senin–Minggu), walau nol.
    """
    dari, sampai = _rentang(date_from, date_to)
    param = {"dari": dari, "sampai": sampai}

    per_layanan = (
        await session.execute(
            text(
                """
                SELECT s.id AS service_id, s.nama, count(*)::int AS total
                FROM visits v
                JOIN services s ON s.id = v.service_id
                WHERE v.status <> 'batal'
                  AND v.visit_date BETWEEN :dari AND :sampai
                GROUP BY s.id, s.nama
                ORDER BY total DESC, s.nama
                """
            ).bindparams(**param)
        )
    ).mappings().all()

    per_sesi = dict(
        (
            await session.execute(
                text(
                    """
                    SELECT sesi, count(*)::int AS total
                    FROM visits
                    WHERE status <> 'batal'
                      AND visit_date BETWEEN :dari AND :sampai
                    GROUP BY 1
                    """
                ).bindparams(**param)
            )
        ).all()
    )

    per_hari = dict(
        (
            await session.execute(
                text(
                    """
                    SELECT extract(isodow FROM visit_date)::int AS dow,
                           count(*)::int AS total
                    FROM visits
                    WHERE status <> 'batal'
                      AND visit_date BETWEEN :dari AND :sampai
                    GROUP BY 1
                    """
                ).bindparams(**param)
            )
        ).all()
    )

    return {
        "per_layanan": [
            {
                "service_id": row["service_id"],
                "nama": row["nama"],
                "total": row["total"],
            }
            for row in per_layanan
        ],
        "per_sesi": [
            {"sesi": sesi, "total": per_sesi.get(sesi, 0)} for sesi in _SESI
        ],
        "per_hari_minggu": [
            {"hari": _HARI_NAMA[dow - 1], "total": per_hari.get(dow, 0)}
            for dow in range(1, 8)
        ],
    }


async def insight_terbaru(session: AsyncSession, scope: str) -> dict:
    """Baca batch ringkasan LLM terakhir untuk satu scope.

    Endpoint tidak pernah memanggil LLM; data hanya diisi job mingguan.
    Belum ada batch -> `generated_at` null dan daftar kosong.
    """
    row = (
        await session.execute(
            text(
                """
                SELECT generated_at, sumber, narasi
                FROM llm_summaries
                WHERE scope = :scope
                ORDER BY generated_at DESC, id DESC
                LIMIT 1
                """
            ).bindparams(scope=scope)
        )
    ).mappings().first()
    if row is None:
        return {
            "generated_at": None,
            "sumber": None,
            "periode": {"dari": None, "sampai": None},
            "narasi": {},
        }

    narasi = row["narasi"] or {}
    return {
        "generated_at": row["generated_at"],
        "sumber": row["sumber"],
        "periode": {
            "dari": narasi.get("periode", {}).get("dari"),
            "sampai": narasi.get("periode", {}).get("sampai"),
        },
        "narasi": narasi,
    }
