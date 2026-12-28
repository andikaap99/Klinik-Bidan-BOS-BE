# Profil Usia Pasien (Rule-Based)

Panel "Profil Usia Dominan" di dashboard bidan. **Bukan model K-Means** — PM dan
tim DS memutuskan memakai aturan usia sederhana. Dokumen ini menjelaskan aturan,
endpoint, dan alasan tidak memakai clustering ML.

- Endpoint: `GET /api/v1/analytics/clustering`
- Kode: `app/routers/analytics.py`, `app/services/analytics_service.py`,
  `app/schemas/analytics.py`
- Tag OpenAPI: `analitik`

## 1. Aturan segmen

| Segmen | Aturan |
|---|---|
| `Bayi` | usia < 12 bulan |
| `Anak` | 12 bulan ≤ usia < 14 tahun |
| `Dewasa` | usia ≥ 14 tahun |

Usia dihitung per kunjungan dari `patients.tanggal_lahir` + `visits.visit_date`
(fungsi PostgreSQL `age()`), bukan umur saat ini.

Aturan ini **mereproduksi persis** angka artefak DS pada data latih (2.409
kunjungan s.d. 2026-11-30): Bayi 403 (16,73%), Anak 188 (7,80%), Dewasa 1.818
(75,47%).

## 2. Kenapa rule-based, bukan K-Means

Paket DS juga menyertakan K-Means k=3 (`ml` di `HasilAkhirModel.zip`) dengan
label usia 0–13 / 15–32 / 33–77. Alasan aturan yang dipakai:

- Keputusan PM & DS: label Bayi/Anak/Dewasa lebih mudah dijelaskan ke klinik.
- K-Means hanya memakai satu fitur (umur), sehingga hasilnya praktis pemotongan
  usia; ARI vs aturan hanya 0,416.
- Rule-based selalu mengikuti data baru tanpa artefak model, tanpa
  versi `scikit-learn`, dan tanpa risiko centroid basi.

## 3. Dihitung saat request (bukan job)

Berbeda dari forecasting (`/predict`) yang membaca batch hasil job harian,
endpoint ini menghitung langsung dari tabel `visits` + `patients` setiap kali
dipanggil. Tidak ada cron, tidak ada tabel hasil, tidak ada cache.

Kunjungan berstatus `batal` tidak dihitung.

## 4. Parameter & response

Parameter opsional:

| Parameter | Arti |
|---|---|
| `date_from` | Batas awal `visit_date` (inklusif) |
| `date_to` | Batas akhir `visit_date` (inklusif) |

- **Tanpa parameter** → seluruh riwayat.
- **30 hari terakhir** → kirim rentangnya sendiri, mis.
  `?date_from=2026-11-29&date_to=2026-12-28`.

Contoh response:

```json
{
  "periode": { "dari": null, "sampai": null },
  "total_kunjungan": 2409,
  "terbanyak": {
    "segmen": "Dewasa",
    "jumlah_kunjungan": 1818,
    "persentase": 75.47
  },
  "segmen": [
    {
      "segmen": "Bayi",
      "jumlah_kunjungan": 403,
      "persentase": 16.73,
      "layanan_top3": [
        { "kode": "IMUNISASI", "nama": "Imunisasi", "jumlah": 329 },
        { "kode": "PIJAT_BAYI", "nama": "Pijat Bayi", "jumlah": 65 },
        { "kode": "BEROBAT", "nama": "Berobat", "jumlah": 9 }
      ]
    },
    { "segmen": "Anak", "jumlah_kunjungan": 188, "persentase": 7.8, "layanan_top3": [] },
    { "segmen": "Dewasa", "jumlah_kunjungan": 1818, "persentase": 75.47, "layanan_top3": [] }
  ]
}
```

Catatan perilaku:

- Ketiga segmen **selalu** dikembalikan (jumlah 0 bila tidak ada data).
- `terbanyak` = segmen dengan kunjungan terbanyak; `null` jika periode kosong.
- `layanan_top3` diurutkan jumlah menurun, lalu kode layanan.
- Persentase dibulatkan 2 desimal.

## 5. Akses & error

- Hanya **bidan** (pasien 403, tanpa token 401).
- Format tanggal salah → 422 `VALIDATION_ERROR`.

## 6. Batasan

1. Angka mengikuti data di DB aplikasi. Selama riwayat historis belum dimasukkan,
   hasilnya kecil/tidak representatif.
2. Usia dihitung saat kunjungan; pasien yang melewati batas usia antar kunjungan
   bisa berpindah segmen (perilaku yang diinginkan).
3. Hanya segmen usia; "Kelompok Diagnosa" dan "Pola Kunjungan" tetap terpisah dan
   belum diimplementasikan.

## 7. Verifikasi

```bash
uv run pytest tests/test_clustering.py -q
curl -s "http://localhost:8000/api/v1/analytics/clustering" \
  -H "Authorization: Bearer <token-bidan>"
```
