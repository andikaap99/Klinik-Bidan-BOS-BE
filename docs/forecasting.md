# Forecasting Kedatangan 7 Hari

Dokumen khusus fitur prediksi kedatangan pasien (`GET /predict`) dan job
terjadwalnya. Berbeda dari **estimasi waktu tunggu** (`GET /estimation`) yang
rule-based: fitur ini memprediksi **jumlah kedatangan per hari per layanan**
untuk 7 hari ke depan.

- Kode job: `app/jobs/forecast.py`
- Paket model: `ml/forecasting/` (paket handoff DS tahap 4.5.2, dipakai apa adanya)
- Image job: `Dockerfile.forecast` + service `forecast` di `compose.yaml`
- Endpoint: `GET /api/v1/predict` (`app/routers/predict.py`, `app/services/predict_service.py`, `app/schemas/predict.py`)

## 1. Model

| Alias | Model | Artefak | Dipakai job? |
|---|---|---|---|
| `challenger` | Poisson Regressor + fitur `lengkap` | 56 joblib = 8 layanan × 7 horizon | **Ya (default)** |
| `champion` | Holt-Winters | 8 joblib = 8 layanan | Tidak |

- Fitur `challenger` (11): `lag_1`, `lag_7`, `lag_14`, `rolling_mean_7`, dummy hari
  Senin–Sabtu (Minggu = acuan), `is_holiday` (`holidays.ID()`).
- `champion` Holt-Winters **terkunci di origin 2026-11-30** (tidak bisa
  memprediksi tanggal setelah cutoff), jadi job berkala selalu memakai
  `challenger`.
- Data latih paket: 699 hari (2025-01-01 s/d **2026-11-30**), 8 layanan, 2.409
  kunjungan. Desember 2026 tidak dipakai untuk latih/evaluasi.
- Metrik validasi silang (25 fold): MASE 1,010 (`challenger`) dan 1,018
  (`champion`) — praktis setara ramalan naif (MASE 1,000). Deviansi berbobot
  volume `champion` sedikit lebih baik (1,249 vs 1,267). Karena itu klaim
  akurasi harus konservatif.
- Runtime **tidak membutuhkan MLflow**; model dimuat langsung dari joblib.

Detail asli dari tim DS: `ml/forecasting/README_HANDOFF.md`,
`kontrak_model.md`, `metrik_dan_batasan.md`, `model_info.json`.

## 2. Kontrak input model

Long-format dengan kolom `tanggal`, `layanan`, `kunjungan`:

- `tanggal`: deret harian **lengkap tanpa celah** (minimal 14 hari, job memakai 30).
- `layanan`: tepat 8 nama kanonik `KB`, `Berobat`, `Ibu hamil`, `Imunisasi`,
  `USG`, `Pijat bayi`, `Ibu bersalin`, `Program kehamilan`.
- `kunjungan`: angka ≥ 0, tanpa NaN/duplikat.

Mapping kode layanan DB → nama kanonik ada di `app/jobs/forecast.py`
(`KODE_KE_LAYANAN`):

| Kode DB | Nama kanonik model |
|---|---|
| `KB` | KB |
| `BEROBAT` | Berobat |
| `IBU_HAMIL` | Ibu hamil |
| `IMUNISASI` | Imunisasi |
| `USG` | USG |
| `PIJAT_BAYI` | Pijat bayi |
| `IBU_BERSALIN` | Ibu bersalin |
| `PROGRAM_KEHAMILAN` | Program kehamilan |

Output model: 63 baris = (8 layanan + `TOTAL`) × 7 hari, kolom `model_alias`,
`kode_model`, `origin_tanggal`, `tanggal_ramalan`, `horizon`, `layanan`,
`prediksi` (desimal ≥ 0, tidak dibulatkan).

## 3. Alur job (`app/jobs/forecast.py`)

1. `origin` = **kemarin** (tanggal terakhir yang datanya lengkap, Asia/Jakarta).
   Target ramalan = `origin+1` s/d `origin+7` (hari ini s/d H+6).
2. Ambil agregat kunjungan 30 hari (`origin-29` s/d `origin`) dari `visits`
   (status ≠ `batal`) di-join `services`.
3. Bentuk grid 30 hari × 8 layanan; hari tanpa kunjungan **dan hari tutup**
   (`clinic_closures`) diisi **0** — jangan pakai `v_daily_visits_filled`
   karena view itu membuang tanggal tutup sehingga deretnya bercelah.
4. Panggil `prediksi(df, model="challenger")` dari `ml/forecasting/prediksi.py`.
5. Simpan 56 baris (baris `TOTAL` dilewati) ke tabel `forecasts`:
   `target_date`, `service_id`, `predicted_count` (dibulatkan 2 desimal),
   `generated_at` (satu nilai `now()` transaksi untuk satu batch).
6. Batch lama tidak dihapus; endpoint membaca `generated_at` terbaru
   (`v_latest_forecast` memakai definisi yang sama).

Kode keluar: `0` sukses, `1` data/model tidak valid (mis. layanan wajib belum
ada di DB), `2` konfigurasi kurang (`DATABASE_URL` kosong).

## 4. Cara menjalankan

Manual:

```bash
docker compose run --rm forecast
```

Service `forecast` memakai `profiles: ["job"]`, jadi tidak ikut
`docker compose up -d`.

Cron host (harian 02:00 — data kemarin sudah lengkap):

```cron
0 2 * * * cd /home/rizqi/Projekan/be_dss_klinik && docker compose run --rm forecast >> /tmp/opencode/forecast.log 2>&1
```

Image terpisah (`Dockerfile.forecast`, `python:3.11-slim`) karena dependency ML
berat dan versinya terkunci:

- forecasting: `pandas==3.1.2`, `numpy==2.4.6`, `scikit-learn==1.9.1`,
  `joblib==1.6.0`, `statsmodels==0.15.0`, `holidays==0.111` (+ `psycopg[binary]`
  untuk DB).
- Paket clustering/klasifikasi (belum dipakai) butuh `scikit-learn==1.7.2` dan
  tidak kompatibel dengan 1.9.x — kalau nanti dipakai, buat image/environment
  terpisah.
- Folder `ml/` dikecualikan dari `ruff` (kode vendor, tidak diubah).

## 5. Endpoint `GET /predict` (kontrak §8.1)

- Role: **bidan** (pasien 403, tanpa token 401).
- Parameter: `service_id` opsional (integer 1..32767; di luar itu 422).
- Membaca batch terakhir `forecasts`; respons dikelompokkan per `target_date`
  naik:

```json
{
  "generated_at": "2026-12-28T02:00:00+07:00",
  "data": [
    {
      "target_date": "2026-12-28",
      "total": 9.3,
      "layanan": [
        { "service_id": 1, "kode": "IBU_HAMIL", "nama": "Pemeriksaan Ibu Hamil", "predicted_count": 6.2 },
        { "service_id": 2, "kode": "IMUNISASI", "nama": "Imunisasi", "predicted_count": 3.1 }
      ]
    }
  ]
}
```

- Job belum pernah jalan: `{ "generated_at": null, "data": [] }`.
- `service_id` memfilter `layanan`; `total` = jumlah `predicted_count` layanan
  yang dikembalikan pada tanggal itu. `service_id` yang tidak ada → `data: []`
  dengan `generated_at` tetap terisi.
- Aplikasi **tidak** memicu prediksi; endpoint hanya membaca hasil job.

## 6. Batasan dan risiko

1. MASE ≈ 1,0: model belum terbukti lebih baik dari ramalan naif; pakai sebagai
   angka operasional, bukan klaim akurasi.
2. Tidak ada retraining otomatis; artefak dibekukan pada data cutoff 2026-11-30.
   Data baru setelah itu tidak mengubah model — hanya memengaruhi fitur lag.
3. Hari tutup di input diisi 0 (sama seperti hari tanpa kunjungan); model tidak
   punya fitur khusus hari tutup.
4. `holidays.ID()` mengikuti versi library; update `holidays` bisa mengubah
   fitur kalender.
5. Jika data DB belum mencakup riwayat yang cukup, grid tetap 30 hari (mayoritas
   0) dan prediksi mendekati nol — bukan error.
6. Tabel `forecasts` bertambah 56 baris per eksekusi tanpa pembersihan otomatis;
   batch lama bisa dihapus manual bila perlu.
7. Jika master layanan berubah (kode wajib hilang), job berhenti dengan kode
   keluar `1` sampai mapping diperbarui.

## 7. Verifikasi

```bash
uv run pytest tests/test_forecast_job.py tests/test_predict.py -q
docker compose run --rm forecast          # harus: "forecast selesai ... 56 baris tersimpan"
curl -s http://localhost:8000/api/v1/predict -H "Authorization: Bearer <token-bidan>"
```
