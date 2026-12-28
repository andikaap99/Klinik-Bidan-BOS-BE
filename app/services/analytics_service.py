"""Analitik rule-based (kontrak 8.x).

Aturan segmen usia mengikuti pembanding paket DS dan sudah diverifikasi
mereproduksi angka artefak (403 / 188 / 1818 pada data latih):
- Bayi   : usia < 12 bulan
- Anak   : 12 bulan <= usia < 14 tahun
- Dewasa : usia >= 14 tahun

Tidak ada model KMeans yang dijalankan di runtime; label dihitung per request
dari `patients.tanggal_lahir` + `visits.visit_date`.
"""

from datetime import date

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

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
