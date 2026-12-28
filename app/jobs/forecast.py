"""Job forecast harian: prediksi kedatangan 7 hari ke `forecasts`.

Jalankan lewat cron host:
    docker compose run --rm forecast

Sumber model: `ml/forecasting/prediksi.py` (paket handoff 4.5.2, alias
`challenger` = Poisson Regressor). `champion` (Holt-Winters) terkunci di
origin 2026-11-30 sehingga tidak dipakai job berkala.

Impor pandas/sklearn dilakukan di dalam `run()` agar helper murni modul ini
bisa diuji tanpa dependency ML terpasang.
"""

from __future__ import annotations

import importlib.util
import os
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

# Kode layanan di DB -> nama kanonik paket model (urutan kanonik manifest).
KODE_KE_LAYANAN: dict[str, str] = {
    "KB": "KB",
    "BEROBAT": "Berobat",
    "IBU_HAMIL": "Ibu hamil",
    "IMUNISASI": "Imunisasi",
    "USG": "USG",
    "PIJAT_BAYI": "Pijat bayi",
    "IBU_BERSALIN": "Ibu bersalin",
    "PROGRAM_KEHAMILAN": "Program kehamilan",
}
LAYANAN_KE_KODE: dict[str, str] = {v: k for k, v in KODE_KE_LAYANAN.items()}

# Jendela input: 30 hari terakhir (contoh resmi paket 4.5.2; minimal model 14 hari).
WINDOW_DAYS = 30
MODEL_ALIAS = "challenger"


def domain_hari(origin: date, jumlah: int = WINDOW_DAYS) -> list[date]:
    """Daftar tanggal naik, berakhir di `origin` (inklusif)."""
    return [origin - timedelta(days=i) for i in range(jumlah - 1, -1, -1)]


def build_input_rows(
    origin: date, terhitung: dict[tuple[date, str], int]
) -> list[dict]:
    """Grid lengkap `jumlah hari x 8 layanan`; hari kosong/hari tutup = 0.

    `terhitung` = {(visit_date, kode_layanan): jumlah_kunjungan}. Hari yang
    tidak ada di peta (termasuk hari tutup) diisi 0 agar deret tanggal tidak
    berlubang — `prediksi.py` menolak input bercelah.
    """
    rows: list[dict] = []
    for tanggal in domain_hari(origin):
        for kode, layanan in KODE_KE_LAYANAN.items():
            rows.append(
                {
                    "tanggal": tanggal.isoformat(),
                    "layanan": layanan,
                    "kunjungan": int(terhitung.get((tanggal, kode), 0)),
                }
            )
    return rows


def _ke_tanggal(nilai) -> date:
    if isinstance(nilai, datetime):
        return nilai.date()
    if isinstance(nilai, date):
        return nilai
    return date.fromisoformat(str(nilai)[:10])


def rows_to_insert(
    output_rows: list[dict], service_ids: dict[str, int]
) -> list[tuple[date, int, float]]:
    """Ubah output `prediksi()` menjadi baris tabel `forecasts`.

    - Baris `TOTAL` dilewati (total dihitung dari jumlah layanan saat dibaca).
    - Nama layanan kanonik dipetakan balik ke `service_id` lewat kode.
    - `prediksi` dibulatkan 2 desimal (kolom `numeric(8,2)`).
    """
    hasil: list[tuple[date, int, float]] = []
    for row in output_rows:
        layanan = str(row["layanan"])
        if layanan == "TOTAL":
            continue
        kode = LAYANAN_KE_KODE[layanan]
        target_date = _ke_tanggal(row["tanggal_ramalan"])
        predicted = round(max(float(row["prediksi"]), 0.0), 2)
        hasil.append((target_date, int(service_ids[kode]), predicted))
    return hasil


def _baca_input(conn, origin: date) -> dict[tuple[date, str], int]:
    """Agregat kunjungan (tanpa `batal`) dalam jendela 30 hari."""
    awal = origin - timedelta(days=WINDOW_DAYS - 1)
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT v.visit_date, s.kode, count(*)::int
            FROM visits v
            JOIN services s ON s.id = v.service_id
            WHERE v.visit_date BETWEEN %s AND %s
              AND v.status <> 'batal'
            GROUP BY v.visit_date, s.kode
            """,
            (awal, origin),
        )
        return {(tgl, kode): total for tgl, kode, total in cur.fetchall()}


def _service_ids(conn) -> dict[str, int]:
    with conn.cursor() as cur:
        cur.execute("SELECT kode, id FROM services")
        return {kode: sid for kode, sid in cur.fetchall()}


def _muat_prediksi():
    """Impor `ml/forecasting/prediksi.py` (file tunggal, bukan package)."""
    path = Path(__file__).resolve().parents[2] / "ml" / "forecasting" / "prediksi.py"
    spec = importlib.util.spec_from_file_location("ml_forecasting_prediksi", path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Modul prediksi tidak ditemukan: {path}")
    modul = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modul)
    return modul


def _simpan(conn, rows: list[tuple[date, int, float]]) -> None:
    """Simpan satu batch; `now()` transaksi sama untuk semua baris."""
    with conn.cursor() as cur:
        cur.executemany(
            """
            INSERT INTO forecasts (target_date, service_id, predicted_count, generated_at)
            VALUES (%s, %s, %s, now())
            """,
            rows,
        )


def run(origin: date | None = None, db_url: str | None = None) -> int:
    """Ambil riwayat, jalankan model, tulis `forecasts`. Return kode keluar."""
    import pandas as pd
    import psycopg

    tz = ZoneInfo(os.environ.get("TZ", "Asia/Jakarta"))
    if origin is None:
        # Data kemarin sudah lengkap; target ramalan = hari ini s/d H+6.
        origin = datetime.now(tz).date() - timedelta(days=1)
    db_url = db_url or os.environ.get("DATABASE_URL", "")
    if not db_url:
        print("DATABASE_URL belum di-set", file=sys.stderr)
        return 2

    with psycopg.connect(db_url) as conn:
        service_ids = _service_ids(conn)
        kurang = sorted(set(KODE_KE_LAYANAN) - set(service_ids))
        if kurang:
            print(f"Layanan wajib belum ada di DB: {kurang}", file=sys.stderr)
            return 1
        terhitung = _baca_input(conn, origin)
        data = pd.DataFrame(build_input_rows(origin, terhitung))
        hasil = _muat_prediksi().prediksi(data, model=MODEL_ALIAS)
        rows = rows_to_insert(hasil.to_dict("records"), service_ids)
        if not rows:
            print("Model tidak menghasilkan baris; batal simpan", file=sys.stderr)
            return 1
        _simpan(conn, rows)

    print(
        f"forecast selesai: origin={origin.isoformat()}, "
        f"model={MODEL_ALIAS}, {len(rows)} baris tersimpan"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(run())
