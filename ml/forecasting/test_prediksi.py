"""Tes mandiri paket forecasting 4.5.2 (jalankan dari folder forecasting).

Contoh:
    python test_prediksi.py -v

Tes tidak membutuhkan MLflow. Dependensi mengikuti requirements.txt.
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import prediksi as modul_prediksi  # noqa: E402

CONTOH_INPUT = HERE / "contoh_input.csv"
CONTOH_OUTPUT = HERE / "contoh_output.csv"
METADATA = HERE / "metadata_fitur.json"


class TesPaketHandoff(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.input = pd.read_csv(CONTOH_INPUT, encoding="utf-8-sig")
        cls.output_contoh = pd.read_csv(CONTOH_OUTPUT, encoding="utf-8-sig")
        cls.metadata = json.loads(METADATA.read_text(encoding="utf-8"))

    def test_manifest_dan_jumlah_model(self):
        man_ch = modul_prediksi.muat_manifest("challenger", HERE / "model")
        man_cp = modul_prediksi.muat_manifest("champion", HERE / "model")
        self.assertEqual(man_ch["kode_model"], "poisson")
        self.assertEqual(man_cp["kode_model"], "hw")
        self.assertEqual(len(man_ch["model"]), 56)
        self.assertEqual(len(man_cp["model"]), 8)
        self.assertEqual(len(man_ch["fitur"]), 11)
        self.assertEqual(int(man_ch["horizon_maks"]), 7)
        self.assertEqual(int(man_cp["horizon_maks"]), 7)
        for man in (man_ch, man_cp):
            folder = HERE / "model" / man["alias"]
            for item in man["model"]:
                self.assertTrue((folder / item["file"]).is_file(), item["file"])
            self.assertTrue((folder / "manifest.json").is_file())

    def test_metadata_fitur(self):
        self.assertEqual(self.metadata["fitur_set"], "lengkap")
        self.assertEqual(int(self.metadata["n_fitur"]), 11)
        self.assertEqual(len(self.metadata["urutan_fitur"]), 11)
        for fitur in self.metadata["urutan_fitur"]:
            self.assertIn(fitur, self.metadata["definisi"])

    def test_input_contoh(self):
        self.assertEqual(list(self.input.columns), ["tanggal", "layanan", "kunjungan"])
        self.assertEqual(len(self.input), 30 * 8)
        self.assertEqual(self.input["layanan"].nunique(), 8)
        self.assertGreaterEqual(self.input["kunjungan"].min(), 0)

    def test_challenger_struktur_dan_nilai(self):
        out = modul_prediksi.prediksi(self.input, model="challenger", model_dir=HERE / "model")
        self.assertEqual(list(out.columns), modul_prediksi.KOLOM_OUTPUT)
        self.assertEqual(len(out), 7 * 9)
        self.assertEqual(int(out["horizon"].max()), 7)
        self.assertEqual(out["layanan"].nunique(), 9)
        self.assertTrue(np.isfinite(out["prediksi"]).all())
        self.assertGreaterEqual(out["prediksi"].min(), 0.0)
        self.assertEqual(out["origin_tanggal"].unique().tolist(), ["2026-11-30"])
        self.assertEqual(out["tanggal_ramalan"].min(), "2026-12-01")
        self.assertEqual(out["tanggal_ramalan"].max(), "2026-12-07")
        # TOTAL = penjumlahan 8 layanan (tanpa pembulatan) per tanggal.
        for (tgl, h), grup in out.groupby(["tanggal_ramalan", "horizon"]):
            total = grup.loc[grup["layanan"] == "TOTAL", "prediksi"]
            layanan = grup.loc[grup["layanan"] != "TOTAL", "prediksi"]
            self.assertEqual(len(total), 1, (tgl, h))
            self.assertEqual(len(layanan), 8, (tgl, h))
            self.assertAlmostEqual(float(total.iloc[0]), float(layanan.sum()),
                                   places=9, msg=f"TOTAL beda pada {tgl} h={h}")

    def test_contoh_output_sama_dengan_prediksi_ulang(self):
        out = modul_prediksi.prediksi(self.input, model="challenger", model_dir=HERE / "model")
        pd.testing.assert_frame_equal(
            out.reset_index(drop=True), self.output_contoh.reset_index(drop=True),
            check_exact=False, atol=1e-12, rtol=0,
        )

    def test_champion_struktur(self):
        out = modul_prediksi.prediksi(self.input, model="champion", model_dir=HERE / "model")
        self.assertEqual(len(out), 63)
        self.assertEqual(out["kode_model"].unique().tolist(), ["hw"])
        self.assertGreaterEqual(out["prediksi"].min(), 0.0)
        self.assertEqual(out["tanggal_ramalan"].min(), "2026-12-01")
        self.assertEqual(out["tanggal_ramalan"].max(), "2026-12-07")
        for _, grup in out.groupby(["tanggal_ramalan", "horizon"]):
            total = float(grup.loc[grup["layanan"] == "TOTAL", "prediksi"].iloc[0])
            jumlah = float(grup.loc[grup["layanan"] != "TOTAL", "prediksi"].sum())
            self.assertAlmostEqual(total, jumlah, places=9)

    def test_deterministik(self):
        a = modul_prediksi.prediksi(self.input.copy(), model="challenger", model_dir=HERE / "model")
        b = modul_prediksi.prediksi(self.input.copy(), model="challenger", model_dir=HERE / "model")
        pd.testing.assert_frame_equal(a, b)

    def test_tidak_membutuhkan_mlflow(self):
        sumber = (HERE / "prediksi.py").read_text(encoding="utf-8")
        self.assertNotIn("import mlflow", sumber)
        self.assertNotIn("mlflow_store", sumber)
        self.assertNotIn("from mlflow", sumber)

    def test_input_tidak_valid(self):
        with self.assertRaises(ValueError):
            modul_prediksi.prediksi(self.input.drop(columns=["kunjungan"]), model="challenger",
                                    model_dir=HERE / "model")
        # layanan kurang
        kurang = self.input[self.input["layanan"] != "USG"].copy()
        with self.assertRaises(ValueError):
            modul_prediksi.prediksi(kurang, model="challenger", model_dir=HERE / "model")
        # duplikat
        dup = pd.concat([self.input, self.input.iloc[[0]]], ignore_index=True)
        with self.assertRaises(ValueError):
            modul_prediksi.prediksi(dup, model="challenger", model_dir=HERE / "model")
        # negatif
        neg = self.input.copy()
        neg.loc[neg.index[0], "kunjungan"] = -1
        with self.assertRaises(ValueError):
            modul_prediksi.prediksi(neg, model="challenger", model_dir=HERE / "model")
        # tanggal bolong
        tanggal_unik = sorted(self.input["tanggal"].unique())
        hilang = tanggal_unik[5]
        bolong = self.input[self.input["tanggal"] != hilang].copy()
        with self.assertRaises(ValueError):
            modul_prediksi.prediksi(bolong, model="challenger", model_dir=HERE / "model")
        # riwayat terlalu pendek
        pendek = self.input[self.input["tanggal"].isin(tanggal_unik[-5:])].copy()
        with self.assertRaises(ValueError):
            modul_prediksi.prediksi(pendek, model="challenger", model_dir=HERE / "model")

    def test_cli_challenger_dan_champion(self):
        with tempfile.TemporaryDirectory(prefix="tes_handoff_") as td:
            td = Path(td)
            for alias in ("challenger", "champion"):
                keluaran = td / f"out_{alias}.csv"
                proses = subprocess.run(
                    [sys.executable, str(HERE / "prediksi.py"),
                     "--input", str(CONTOH_INPUT),
                     "--output", str(keluaran),
                     "--model", alias],
                    cwd=str(HERE), capture_output=True, text=True, check=False,
                )
                self.assertEqual(proses.returncode, 0, proses.stderr)
                hasil = pd.read_csv(keluaran, encoding="utf-8-sig")
                self.assertEqual(len(hasil), 63)
                self.assertEqual(hasil["prediksi"].isna().sum(), 0)
            prose_ch = subprocess.run(
                [sys.executable, str(HERE / "prediksi.py"),
                 "--input", str(CONTOH_INPUT),
                 "--output", str(td / "out_bukan.csv"),
                 "--model", "bukan_alias"],
                cwd=str(HERE), capture_output=True, text=True, check=False,
            )
            self.assertNotEqual(prose_ch.returncode, 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
