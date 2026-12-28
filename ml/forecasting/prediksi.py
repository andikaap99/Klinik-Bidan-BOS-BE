"""Inferensi paket model 4.5.2 — Klinik Bidan (runtime tanpa MLflow).

Skrip mandiri untuk software engineer / scheduler. Input berupa tabel harian
agregat (long format) berisi kolom ``tanggal``, ``layanan``, ``kunjungan`` untuk
8 layanan. Output berupa ramalan 7 hari ke depan per layanan + baris TOTAL
(penjumlahan bottom-up 8 layanan), prediksi di-clip >= 0 dan tidak dibulatkan.

Model tersedia di folder ``model/``:
  - ``challenger`` : Poisson Regressor + fitur lengkap (56 model = 8 layanan x 7 horizon)
  - ``champion``   : Holt-Winters (8 model, acuan sementara; origin tetap sesuai cutoff)

Contoh pemakaian dari folder forecasting:
    python prediksi.py --input contoh_input.csv --output hasil_ramalan.csv
    python prediksi.py --input contoh_input.csv --output hasil_ramalan.csv --model champion

"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import joblib
import numpy as np
import pandas as pd

KOLOM_INPUT = ["tanggal", "layanan", "kunjungan"]
KOLOM_OUTPUT = [
    "model_alias",
    "kode_model",
    "origin_tanggal",
    "tanggal_ramalan",
    "horizon",
    "layanan",
    "prediksi",
]
NAMA_HARI = [
    "hari_senin", "hari_selasa", "hari_rabu",
    "hari_kamis", "hari_jumat", "hari_sabtu",
]
DAFTAR_ALIAS = ("challenger", "champion")


def _folder_model(model_dir: Path | None = None) -> Path:
    if model_dir is None:
        return Path(__file__).resolve().parent / "model"
    return Path(model_dir)


def muat_manifest(model: str, model_dir: Path | None = None) -> dict:
    """Baca manifest paket model untuk alias tertentu."""
    model = str(model)
    if model not in DAFTAR_ALIAS:
        raise ValueError(
            f"Model {model!r} tidak dikenal. Pilihan yang tersedia: {list(DAFTAR_ALIAS)}"
        )
    folder = _folder_model(model_dir) / model
    jalur = folder / "manifest.json"
    if not jalur.exists():
        raise FileNotFoundError(
            f"Manifest model tidak ditemukan: {jalur}. Pastikan folder forecasting lengkap."
        )
    manifest = json.loads(jalur.read_text(encoding="utf-8"))
    if str(manifest.get("alias", model)) != model:
        raise ValueError(
            f"Manifest {jalur} untuk alias {manifest.get('alias')!r}, bukan {model!r}."
        )
    manifest["_folder"] = str(folder)
    return manifest


def _muat_satu(jalur: Path):
    try:
        return joblib.load(jalur)
    except Exception as exc:  # pragma: no cover - tergantung lingkungan runtime
        raise RuntimeError(
            f"Gagal memuat artefak model {jalur.name}: {exc}. "
            "Pastikan dependensi pada requirements.txt sudah terpasang."
        ) from exc


def _validasi_input(df: pd.DataFrame, manifest: dict) -> pd.DataFrame:
    """Validasi input long-format dan kembalikan tabel lebar tanggal x layanan."""
    kurang = [k for k in KOLOM_INPUT if k not in df.columns]
    if kurang:
        raise ValueError(
            f"Input kekurangan kolom {kurang}. Kolom wajib: {KOLOM_INPUT}"
        )
    data = df[KOLOM_INPUT].copy()
    if data.empty:
        raise ValueError("Input kosong (0 baris).")

    data["tanggal"] = pd.to_datetime(data["tanggal"], errors="coerce").dt.normalize()
    if data["tanggal"].isna().any():
        contoh = int(np.flatnonzero(data["tanggal"].isna().to_numpy())[0])
        raise ValueError(f"Tanggal tidak valid pada baris data ke-{contoh + 1}.")

    data["layanan"] = data["layanan"].astype(str).str.strip()
    data["kunjungan"] = pd.to_numeric(data["kunjungan"], errors="coerce")
    if data["kunjungan"].isna().any():
        contoh = int(np.flatnonzero(data["kunjungan"].isna().to_numpy())[0])
        raise ValueError(f"Kunjungan tidak numerik pada baris ke-{contoh + 1}.")
    nilai = data["kunjungan"].to_numpy(dtype=float)
    if not np.isfinite(nilai).all():
        raise ValueError("Kunjungan mengandung NaN/inf.")
    if (nilai < 0).any():
        raise ValueError("Kunjungan tidak boleh negatif.")

    if data.duplicated(["tanggal", "layanan"]).any():
        dup = data.loc[data.duplicated(["tanggal", "layanan"], keep=False),
                       ["tanggal", "layanan"]].head(3)
        raise ValueError(
            "Input memiliki duplikat (tanggal, layanan), contoh: "
            + "; ".join(f"{r.tanggal:%Y-%m-%d}/{r.layanan}" for r in dup.itertuples())
        )

    layanan_model = [str(x) for x in manifest["layanan_urutan"]]
    layanan_input = sorted(data["layanan"].unique().tolist())
    kurang_layanan = sorted(set(layanan_model) - set(layanan_input))
    lebih_layanan = sorted(set(layanan_input) - set(layanan_model))
    if kurang_layanan or lebih_layanan:
        raise ValueError(
            "Daftar layanan tidak sesuai paket model. "
            f"Kurang: {kurang_layanan}; tidak dikenal: {lebih_layanan}; "
            f"wajib: {layanan_model}"
        )

    lebar = (data.pivot(index="tanggal", columns="layanan", values="kunjungan")
             .sort_index())
    lebar = lebar.reindex(columns=layanan_model)
    if lebar.isna().any().any():
        # Cari sel tanggal x layanan yang hilang untuk pesan yang jelas.
        hilang = lebar.stack(future_stack=True)
        hilang = hilang[hilang.isna()].head(3)
        contoh = "; ".join(f"{t:%Y-%m-%d}/{l}" for t, l in hilang.index)
        raise ValueError(
            "Grid tanggal x layanan tidak lengkap (ada sel kosong/missing). "
            f"Contoh: {contoh}"
        )

    tanggal = lebar.index
    harapan = pd.date_range(tanggal.min(), tanggal.max(), freq="D")
    if len(harapan) != len(tanggal) or not (tanggal == harapan).all():
        raise ValueError(
            "Tanggal input harus deret harian lengkap tanpa hari yang terlewat "
            f"({tanggal.min():%Y-%m-%d} s/d {tanggal.max():%Y-%m-%d}, "
            f"{len(tanggal)} baris tanggal vs {len(harapan)} hari kalender)."
        )

    min_riwayat = int(manifest.get("min_riwayat_hari", 14))
    if len(lebar) < min_riwayat:
        raise ValueError(
            f"Riwayat input {len(lebar)} hari; minimal {min_riwayat} hari berurutan "
            "per layanan untuk membentuk lag 14 dan rolling mean 7."
        )
    return lebar.astype(float)


def _hari_libur_set(tanggal_target: pd.DatetimeIndex) -> set[pd.Timestamp]:
    try:
        import holidays as lib_holidays
    except ImportError as exc:  # pragma: no cover
        raise ImportError(
            "Pustaka holidays belum terpasang. Jalankan: "
            "python -m pip install -r requirements.txt"
        ) from exc
    daftar_tahun = sorted({int(t.year) for t in tanggal_target})
    libur = lib_holidays.ID(years=daftar_tahun)
    return {pd.Timestamp(t).normalize() for t in libur.keys()}


def _fitur_ramalan(lebar: pd.DataFrame, origin: pd.Timestamp, horizon: int,
                   fitur_cols: list[str], libur_set: set[pd.Timestamp],
                   manifest: dict) -> pd.DataFrame:
    """Bangun fitur untuk origin terakhir dan seluruh horizon (direct)."""
    if origin != lebar.index.max():
        raise ValueError("Origin harus merupakan tanggal terakhir pada input.")
    if len(lebar) < 14:
        raise ValueError("Butuh minimal 14 hari riwayat untuk lag 14.")
    wajib_fitur = {"lag_1", "lag_7", "lag_14", "rolling_mean_7", "is_holiday",
                   *NAMA_HARI}
    kurang_fitur = sorted(wajib_fitur - set(fitur_cols))
    if kurang_fitur:
        raise ValueError(f"Manifest fitur tidak didukung; kurang: {kurang_fitur}")

    layanan_urutan = [str(x) for x in manifest["layanan_urutan"]]
    target_dates = pd.date_range(origin + pd.Timedelta(days=1), periods=horizon, freq="D")
    baris = []
    for layanan in layanan_urutan:
        y = lebar[layanan].to_numpy(dtype=float)
        if len(y) < 14:
            raise ValueError(f"Riwayat {layanan!r} kurang dari 14 hari.")
        lag_1 = float(y[-1])
        lag_7 = float(y[-7])
        lag_14 = float(y[-14])
        rolling_mean_7 = float(np.mean(y[-7:]))
        for h, target in enumerate(target_dates, start=1):
            row = {
                "layanan": layanan,
                "horizon": int(h),
                "tanggal_ramalan": target.strftime("%Y-%m-%d"),
                "origin_tanggal": origin.strftime("%Y-%m-%d"),
                "target_timestamp": target,
                "lag_1": lag_1,
                "lag_7": lag_7,
                "lag_14": lag_14,
                "rolling_mean_7": rolling_mean_7,
                "is_holiday": int(target.normalize() in libur_set),
            }
            dow = int(target.dayofweek)  # Senin=0 .. Minggu=6 (Minggu = acuan)
            for i, nama in enumerate(NAMA_HARI):
                row[nama] = int(dow == i)
            baris.append(row)
    fitur = pd.DataFrame(baris)
    kolom = ["layanan", "horizon", "tanggal_ramalan", "origin_tanggal",
             "target_timestamp"] + list(fitur_cols)
    return fitur[kolom]


def _tambah_total(tabel: pd.DataFrame, manifest: dict) -> pd.DataFrame:
    """Tambahkan baris TOTAL = penjumlahan 8 layanan per tanggal/horizon."""
    layanan_model = [str(x) for x in manifest["layanan_urutan"]]
    if "TOTAL" in set(tabel["layanan"]):
        raise ValueError("Tabel layanan tidak boleh sudah memuat TOTAL.")
    kunci = ["model_alias", "kode_model", "origin_tanggal", "tanggal_ramalan", "horizon"]
    dasar = (tabel[tabel["layanan"].isin(layanan_model)]
             .groupby(kunci, as_index=False, sort=False)["prediksi"].sum())
    dasar["layanan"] = "TOTAL"
    hasil = pd.concat([tabel, dasar], ignore_index=True)

    urutan_layanan = {nama: i for i, nama in enumerate(layanan_model + ["TOTAL"])}
    hasil["_u"] = hasil["layanan"].map(urutan_layanan)
    hasil = (hasil.sort_values(["tanggal_ramalan", "_u"], kind="stable")
             .drop(columns="_u").reset_index(drop=True))
    return hasil[KOLOM_OUTPUT]


def prediksi(df: pd.DataFrame, model: str = "challenger",
             model_dir: Path | None = None) -> pd.DataFrame:
    """Ramalkan 7 hari ke depan dari input harian long-format."""
    manifest = muat_manifest(model, model_dir)
    lebar = _validasi_input(df, manifest)
    origin = pd.Timestamp(lebar.index.max()).normalize()
    horizon = int(manifest["horizon_maks"])
    kode_model = str(manifest["kode_model"])
    alias = str(manifest["alias"])
    folder = Path(manifest["_folder"])
    layanan_urutan = [str(x) for x in manifest["layanan_urutan"]]

    if kode_model == "poisson":
        fitur_cols = [str(x) for x in manifest["fitur"]]
        target_dates = pd.date_range(origin + pd.Timedelta(days=1), periods=horizon, freq="D")
        libur = _hari_libur_set(target_dates)
        fitur = _fitur_ramalan(lebar, origin, horizon, fitur_cols, libur, manifest)
        peta_model = {}
        for item in manifest["model"]:
            jalur = folder / str(item["file"])
            peta_model[(str(item["layanan"]), int(item["horizon"]))] = _muat_satu(jalur)
        prediksi_nilai = np.empty(len(fitur), dtype=float)
        for i, rec in enumerate(fitur.itertuples(index=False)):
            kunci = (str(rec.layanan), int(rec.horizon))
            if kunci not in peta_model:
                raise ValueError(f"Model {kunci} tidak ditemukan di paket.")
            X = pd.DataFrame(
                [[float(getattr(rec, k)) for k in fitur_cols]],
                columns=fitur_cols,
                dtype=float,
            )
            if not np.isfinite(X.to_numpy(dtype=float)).all():
                raise ValueError(f"Fitur tidak finite untuk {kunci}.")
            nilai = float(np.asarray(peta_model[kunci].predict(X), dtype=float).ravel()[0])
            if not np.isfinite(nilai):
                raise ValueError(f"Prediksi tidak finite untuk {kunci}.")
            prediksi_nilai[i] = max(nilai, 0.0)
        tabel = pd.DataFrame({
            "model_alias": alias,
            "kode_model": kode_model,
            "origin_tanggal": fitur["origin_tanggal"].to_numpy(),
            "tanggal_ramalan": fitur["tanggal_ramalan"].to_numpy(),
            "horizon": fitur["horizon"].astype(int).to_numpy(),
            "layanan": fitur["layanan"].astype(str).to_numpy(),
            "prediksi": prediksi_nilai,
        })
        return _tambah_total(tabel, manifest)

    if kode_model in ("hw", "holt_winters"):
        origin_model = pd.Timestamp(str(manifest["origin_tanggal"])).normalize()
        if origin != origin_model:
            raise ValueError(
                f"Model champion (Holt-Winters) dilatih dengan origin {origin_model:%Y-%m-%d}; "
                f"input berakhir {origin:%Y-%m-%d}. Gunakan model challenger atau "
                "latih ulang paket champion untuk origin baru."
            )
        target_dates = pd.date_range(origin + pd.Timedelta(days=1), periods=horizon, freq="D")
        tanggal_str = [t.strftime("%Y-%m-%d") for t in target_dates]
        baris = []
        for item in manifest["model"]:
            layanan = str(item["layanan"])
            if layanan not in layanan_urutan:
                raise ValueError(f"Manifest memuat layanan tak dikenal: {layanan!r}")
            fit = _muat_satu(folder / str(item["file"]))
            try:
                nilai = np.asarray(fit.forecast(horizon), dtype=float).ravel()
            except Exception as exc:  # pragma: no cover
                raise RuntimeError(f"Gagal forecast Holt-Winters {layanan!r}: {exc}") from exc
            if nilai.shape[0] != horizon or not np.all(np.isfinite(nilai)):
                raise ValueError(f"Hasil forecast Holt-Winters tidak valid untuk {layanan!r}.")
            nilai = np.clip(nilai, 0.0, None)
            for h, (tgl, val) in enumerate(zip(tanggal_str, nilai), start=1):
                baris.append({
                    "model_alias": alias,
                    "kode_model": kode_model,
                    "origin_tanggal": origin.strftime("%Y-%m-%d"),
                    "tanggal_ramalan": tgl,
                    "horizon": int(h),
                    "layanan": layanan,
                    "prediksi": float(val),
                })
        tabel = pd.DataFrame(baris)
        return _tambah_total(tabel, manifest)

    raise ValueError(f"kode_model tidak dikenal pada manifest: {kode_model!r}")


def _ringkas_output(hasil: pd.DataFrame) -> dict:
    layanan = hasil[hasil["layanan"] != "TOTAL"]
    return {
        "baris": int(len(hasil)),
        "baris_layanan": int(len(layanan)),
        "baris_total": int((hasil["layanan"] == "TOTAL").sum()),
        "n_layanan": int(layanan["layanan"].nunique()),
        "horizon": int(hasil["horizon"].max()),
        "origin": str(hasil["origin_tanggal"].iloc[0]),
        "tanggal_awal": str(hasil["tanggal_ramalan"].min()),
        "tanggal_akhir": str(hasil["tanggal_ramalan"].max()),
        "prediksi_min": float(hasil["prediksi"].min()),
        "prediksi_maks": float(hasil["prediksi"].max()),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Inferensi 7 hari Klinik Bidan dari paket model 4.5.2 (tanpa MLflow)"
    )
    parser.add_argument("--input", type=Path, required=True,
                        help="CSV harian long-format: tanggal, layanan, kunjungan")
    parser.add_argument("--output", type=Path, required=True,
                        help="CSV keluaran ramalan 7 hari (layanan + TOTAL)")
    parser.add_argument("--model", choices=list(DAFTAR_ALIAS), default="challenger",
                        help="alias model: challenger (Poisson, default) atau champion (Holt-Winters)")
    parser.add_argument("--model-dir", type=Path, default=None,
                        help="folder paket model (default: ./model di samping prediksi.py)")
    args = parser.parse_args(argv)

    try:
        data = pd.read_csv(args.input, encoding="utf-8-sig")
    except Exception as exc:
        print(f"GAGAL membaca input {args.input}: {exc}", file=sys.stderr)
        return 2
    try:
        hasil = prediksi(data, model=args.model, model_dir=args.model_dir)
    except Exception as exc:
        print(f"GAGAL inferensi: {exc}", file=sys.stderr)
        return 1

    args.output.parent.mkdir(parents=True, exist_ok=True)
    hasil.to_csv(args.output, index=False, encoding="utf-8-sig")
    ringkas = _ringkas_output(hasil)
    print(f"Model            : {args.model} ({hasil['kode_model'].iloc[0]})")
    print(f"Origin           : {ringkas['origin']}")
    print(f"Target ramalan   : {ringkas['tanggal_awal']} s/d {ringkas['tanggal_akhir']} "
          f"(horizon {ringkas['horizon']} hari)")
    print(f"Baris output     : {ringkas['baris']} "
          f"({ringkas['baris_layanan']} layanan + {ringkas['baris_total']} TOTAL)")
    print(f"Rentang prediksi : {ringkas['prediksi_min']:.6g} s/d {ringkas['prediksi_maks']:.6g}")
    print(f"Tersimpan        : {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
