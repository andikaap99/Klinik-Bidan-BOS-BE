# Kontrak Model — Paket Handoff 4.5.2 (`klinik_bidan_forecast`)

Dokumen ini adalah kontrak antar-muka paket inferensi untuk software engineer.
Paket **tidak membutuhkan MLflow** maupun folder `mlflow_store/` saat runtime.
Model yang tersedia di folder `model/`:

| Alias | Model | Jumlah estimator | Status di Registry |
|---|---|---|---|
| `challenger` (default handoff) | Poisson Regressor + fitur `lengkap` | 56 model (8 layanan x 7 horizon) | challenger / kandidat |
| `champion` | Holt-Winters | 8 model (8 layanan) | champion / acuan sementara |

Kedua model dilatih dengan data terverifikasi sampai **2026-11-30** (699 hari).
Data Desember 2026 (31 hari, `is_future == 1`) tidak
dipakai untuk pelatihan, fitur lag/rolling, maupun evaluasi.

## 1. Input

File CSV long-format, encoding UTF-8 (dengan/tanpa BOM), dipisah koma:

| Kolom | Tipe | Aturan |
|---|---|---|
| `tanggal` | tanggal `YYYY-MM-DD` | deret harian lengkap, tanpa hari terlewat |
| `layanan` | teks | tepat 8 layanan: `KB`, `Berobat`, `Ibu hamil`, `Imunisasi`, `USG`, `Pijat bayi`, `Ibu bersalin`, `Program kehamilan` |
| `kunjungan` | angka | bilangan >= 0, tidak boleh kosong/NaN/inf |

Aturan validasi:

- Setiap tanggal harus memuat **semua 8 layanan**; tidak boleh ada sel yang hilang.
- Tidak boleh ada duplikat `(tanggal, layanan)` dan tidak boleh ada layanan asing.
- Riwayat minimal **14 hari berurutan** per layanan (untuk `lag_14` dan `rolling_mean_7`).
- `origin` = tanggal terakhir pada input. Contoh resmi memakai origin **2026-11-30**.
- Model `champion` (Holt-Winters) hanya menghasilkan ramalan untuk origin yang sama
  dengan cutoff pelatihannya (`2026-11-30`). Untuk origin setelah cutoff, gunakan
  `challenger` atau latih ulang paket champion; paket ini tidak melakukan refit otomatis.
- Model `challenger` membentuk fitur lag/rolling dari input yang diberikan. Validasi
  4.5.2 dilakukan untuk origin `2026-11-30`; pemakaian untuk origin lebih baru di luar
  cakupan validasi ini.

Contoh input: `contoh_input.csv` (240 baris = 8 layanan x
30 hari terakhir data terverifikasi).

## 2. Output

File CSV long-format dengan kolom:

| Kolom | Keterangan |
|---|---|
| `model_alias` | `challenger` atau `champion` |
| `kode_model` | `poisson` atau `hw` |
| `origin_tanggal` | tanggal terakhir input (origin) |
| `tanggal_ramalan` | tanggal target ramalan (`YYYY-MM-DD`) |
| `horizon` | bilangan bulat 1..7 |
| `layanan` | 8 layanan + baris `TOTAL` |
| `prediksi` | angka desimal >= 0, **tidak dibulatkan** |

- Jumlah baris output untuk satu alias: (8 layanan + 1 TOTAL) x 7 horizon
  = **63 baris**.
- `TOTAL` = penjumlahan bottom-up 8 layanan untuk tanggal/horizon yang sama;
  bukan model tersendiri.
- Prediksi di-clip minimal 0, tidak dibulatkan ke integer.
- Urutan baris: `tanggal_ramalan` naik, lalu urutan layanan kanonik + `TOTAL`.

## 3. Cara memanggil

Dari folder `handoff/forecasting/`:

```powershell
python -m pip install -r requirements.txt
python prediksi.py --input contoh_input.csv --output hasil_ramalan.csv
python prediksi.py --input contoh_input.csv --output hasil_ramalan.csv --model champion
python test_prediksi.py -v
```

Atau dari Python:

```python
import pandas as pd
from prediksi import prediksi

data = pd.read_csv("contoh_input.csv")
hasil = prediksi(data, model="challenger")   # atau model="champion"
```

CLI mengembalikan kode keluar `0` bila sukses, `1` bila data/input tidak valid,
`2` bila file input tidak dapat dibaca. Tidak ada panggilan jaringan maupun MLflow.

## 4. Integrasi yang disarankan ke aplikasi dashboard

1. Scheduler membaca tabel agregat harian read-only untuk 8 layanan.
2. Scheduler memanggil `prediksi.py` (atau fungsi `prediksi()`) untuk output 7 hari.
3. Hasil ditulis ke tabel aplikasi `hasil_ramalan` (skema final mengikuti software
   engineer; sertakan setidaknya batch/origin, tanggal ramalan, layanan, prediksi).
4. Dashboard membaca batch terbaru dari tabel tersebut.
5. `mlflow_store/` tetap penyimpanan internal DS dan tidak dipanggil saat runtime.

**Catatan kontrak belum final:** nama tabel/kolom skema aplikasi, nama layanan aktual
di database, dan mekanisme scheduler masih menunggu informasi software engineer.
Paket ini memakai nama layanan kanonik proyek dan format CSV yang eksplisit.
