# Metrik Validasi dan Batasan Model — Tahap 4.5.2

## Ringkasan metrik validasi silang (fold 1–25, 175 hari uji)

| model | deviansi_rata_seri | deviansi_berbobot_volume | mae_berbobot_volume | rmse_berbobot_volume | mase_rata_seri |
|---|---|---|---|---|---|
| Holt-Winters (`champion`) | 0.9050 | 1.2487 | 0.8049 | 1.0531 | 1.0182 |
| Poisson Regressor + `lengkap` (`challenger`) | 0.9004 | 1.2673 | 0.7977 | 1.0627 | 1.0103 |
| Ridge Regression + `lengkap` (rencana linier awal) | 0.9220 | 1.2828 | 0.7989 | 1.0607 | 1.0124 |

Semakin kecil semakin baik untuk deviansi, MAE, RMSE, dan MASE. Metrik berasal dari
hasil validasi silang 4.4.2/4.4.3 yang sudah tercatat di MLflow Tracking; **bukan**
metrik pada data latih final dan bukan metrik data uji baru.

## Mengapa bukan regresi linier?

Rencana awal memakai regresi linier; model linier yang diuji di 4.4.3 adalah Ridge
Regression (regresi linier + regularisasi L2). Hasil validasi menunjukkan Poisson
Regressor + fitur `lengkap` lebih baik pada deviansi rata-rata seri dan MASE
dibanding Ridge. Namun Poisson belum konsisten mengalahkan Holt-Winters: Holt-Winters
masih lebih rendah pada deviansi berbobot volume. Karena itu Registry mencatat
Holt-Winters sebagai `champion` (acuan) dan Poisson sebagai `challenger` (kandidat).

## Data dan cutoff

- Data latih: **699 hari** (2025-01-01 s/d 2026-11-30), 8 layanan.
- Desember 2026: **31 hari** (2026-12-01 s/d
  2026-12-31, `is_future == 1`) tidak dipakai untuk latih, fitur, atau evaluasi.
- Fold headline: 1-25 (175 hari uji); fold 26–30 di luar skema.
- Tidak ada tuning hyperparameter pada fold uji.

## Batasan

1. Metrik validasi hanya berlaku untuk skema 25 fold tersebut; tidak ada jaminan performa
   pada data di luar periode/fold itu.
2. Desember 2026 tidak dipakai untuk evaluasi, sehingga `contoh_output.csv` (ramalan
   2026-12-01 s/d 2026-12-07) adalah ilustrasi kontrak inferensi, bukan klaim
   akurasi terhadap data aktual Desember.
3. Fitur `is_holiday` bergantung pada pustaka `holidays` (`holidays.ID()`); perubahan
   definisi hari libur di versi berbeda dapat mengubah fitur kalender.
4. Fitur jatuh tempo pasien tidak dipakai di model final (hanya varian 4.4.3).
5. Prediksi di-clip >= 0, tidak dibulatkan; `TOTAL` = penjumlahan bottom-up 8 layanan.
6. Model final dilatih pada seluruh 699 hari; jika data baru masuk, perlu
   proses retraining/refresh artefak dan registrasi versi baru — paket ini tidak melakukan
   refit otomatis.
7. Promosi `challenger` menjadi `champion` membutuhkan keputusan PM dan bukti tambahan,
   terutama pada agregat deviansi berbobot volume.
