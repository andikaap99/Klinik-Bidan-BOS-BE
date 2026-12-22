-- MLflow butuh database sendiri; tabelnya jangan dicampur ke DB aplikasi.
-- Hanya jalan saat volume pgdata masih kosong. Untuk volume lama: dibuat manual sekali.
CREATE DATABASE mlflow;