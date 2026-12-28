# Paket Forecasting 4.5.2 — Prediksi Kunjungan Harian Klinik Bidan

Paket ini adalah hasil tahap **4.5.2 (Registrasi Model)**. Isinya siap dipakai
software engineer untuk membangkitkan ramalan **7 hari ke depan** dari data
agregat harian 8 layanan. **Runtime tidak membutuhkan MLflow.**

## Isi folder

- `README_HANDOFF.md`
- `contoh_input.csv`
- `contoh_output.csv`
- `kontrak_model.md`
- `metadata_fitur.json`
- `metrik_dan_batasan.md`
- `model/` (folder)
- `model/challenger/` (folder)
- `model/champion/` (folder)
- `model_info.json`
- `prediksi.py`
- `requirements.txt`
- `test_prediksi.py`

- `model/challenger/` — 56 model Poisson Regressor + `manifest.json`
- `model/champion/` — 8 model Holt-Winters + `manifest.json`
- `contoh_input.csv` — 240 baris data harian 30 hari terakhir
  (periode berakhir 2026-11-30)
- `contoh_output.csv` — 63 baris ramalan 2026-12-01 s/d 2026-12-07
  (alias `challenger`)

## Mulai cepat

Jalankan dari folder ini (disarankan virtual environment Python 3.11):

```powershell
python -m pip install -r requirements.txt
python test_prediksi.py -v
python prediksi.py --input contoh_input.csv --output hasil_ramalan.csv
```

Menghasilkan `63 baris` = (8 layanan + TOTAL) x 7 hari.
Varian champion:

```powershell
python prediksi.py --input contoh_input.csv --output hasil_ramalan_champion.csv --model champion
```

## Model mana yang dipakai?

- **`challenger` (default CLI): Poisson Regressor + fitur `lengkap`** — kandidat terbaik
  4.4.3, didaftarkan di Registry dengan alias `challenger` (padanan Staging).
- **`champion`: Holt-Winters** — acuan sementara yang lebih baik pada deviansi berbobot
  volume, didaftarkan dengan alias `champion` (padanan Production).
- Status promosi kandidat ke champion menunggu bukti konsisten dan keputusan PM.
  Secara teknis dashboard dapat memanggil salah satu alias tanpa mengubah kontrak.

Perbandingan plus/minus model vs baseline dan tafsir selisih yang kecil ada di
[`../PANDUAN_MODEL_VS_ATURAN.md`](../PANDUAN_MODEL_VS_ATURAN.md).

## Aturan inferensi

- Input: `tanggal, layanan, kunjungan` (long-format; lihat `kontrak_model.md`).
- Output: `model_alias, kode_model, origin_tanggal, tanggal_ramalan, horizon, layanan, prediksi`.
- Prediksi >= 0, tidak dibulatkan; `TOTAL` = penjumlahan 8 layanan.
- Data pelatihan berakhir **2026-11-30**; Desember 2026 tidak dipakai untuk latih/evaluasi.
  Contoh ramalan 2026-12-01 s/d 2026-12-07 adalah ilustrasi untuk integrasi.

## Integrasi database

Kontrak ini belum mengasumsikan skema tabel aplikasi. Scheduler dapat memanggil
`prediksi.py`/`prediksi()` lalu menulis hasil ke tabel aplikasi (mis. `hasil_ramalan`).
Dashboard membaca batch terbaru; MLflow dan `mlflow_store/` tidak perlu diakses.

## Dependensi

lihat `requirements.txt` (pandas, numpy, scikit-learn, joblib, statsmodels, holidays).
Versi yang tertulis adalah versi yang diuji di lingkungan 4.5.2.
