"""Job ringkasan dashboard berbasis LLM (OpenRouter), jalan Senin 00:00.

Dijalankan berurutan setelah job forecast:
    docker compose run --rm forecast && docker compose run --rm insight

Alur per scope:
1. Hitung agregat dari DB (tanpa data pribadi pasien).
2. Kirim payload agregat ke OpenRouter (JSON mode), validasi Pydantic.
3. Gagal (API key kosong, timeout, HTTP error, JSON tidak valid) -> fallback
   deterministik dari agregat. Job tetap selesai (exit 0).
4. Simpan satu baris per scope dengan `generated_at` yang sama untuk satu batch.

Data yang dikirim ke LLM HANYA agregat: tanpa nama pasien, no_rm, NIK, nomor WA,
alamat, atau keluhan.
"""

from __future__ import annotations

import json
import os
import sys
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import httpx
from pydantic import BaseModel, Field, ValidationError

from app.core.config import get_settings

_OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"

# Prompt template (PM). Aturan ketat: hanya angka dari JSON, tanpa diagnosis/resep.
_ATURAN = (
    "Kamu adalah asisten analitik operasional Klinik Bidan. Tugasmu menulis "
    "ringkasan singkat, jelas, dan berbasis data untuk dashboard internal.\n\n"
    "Aturan ketat:\n"
    "1. Gunakan HANYA angka, label, dan fakta yang ada di JSON input. Jangan "
    "mengarang atau menebak data yang tidak ada.\n"
    "2. Jangan menulis diagnosis medis pasti atau resep/saran dosis obat; fokus "
    "pada tren operasional, risiko kunjungan, dan kesiapan stok/jadwal.\n"
    "3. Bahasa Indonesia yang natural, ringkas, profesional (gaya bullet points "
    "seperti contoh UI).\n"
    "4. Jika ada data kosong/null, sebutkan secara jujur bahwa data belum tersedia.\n"
    "5. Keluarkan HANYA JSON valid sesuai skema yang diminta (tanpa markdown "
    "fence jika parser menuntut JSON murni)."
)

PROMPT_PREDIKSI = (
    _ATURAN
    + '''

Buatkan ringkasan untuk halaman "Prediksi & Operasional Klinik" dari JSON berikut:
{{PAYLOAD}}

Kembalikan JSON dengan struktur:
{
  "ringkasan_prediksi_jatuh_tempo": [
    "bullet 1 (proyeksi total, rentang wajar, periode)",
    "bullet 2 (layanan dominan & statusnya)",
    "bullet 3 (jumlah pasien jatuh tempo & rincian layanan)"
  ],
  "ringkasan_distribusi_statistik": [
    "bullet 1 (rata-rata harian & model sebaran)",
    "bullet 2 (perbedaan antar hari)",
    "bullet 3 (pola fluktuasi mingguan/bulanan)"
  ]
}'''
)

PROMPT_PROFIL = (
    _ATURAN
    + '''

Buatkan ringkasan untuk halaman "Profil Pasien & Pola Penyakit" dari JSON berikut:
{{PAYLOAD}}

Kembalikan JSON dengan struktur:
{
  "ringkasan_profil_obat": [
    "bullet 1 (segmen usia dominan & kaitannya dengan layanan)",
    "bullet 2 (layanan paling sering & profil usianya)",
    "bullet 3 (obat teratas & keterkaitannya dengan layanan)"
  ]
}'''
)


class NarasiPrediksi(BaseModel):
    ringkasan_prediksi_jatuh_tempo: list[str] = Field(min_length=1)
    ringkasan_distribusi_statistik: list[str] = Field(min_length=1)


class NarasiProfil(BaseModel):
    ringkasan_profil_obat: list[str] = Field(min_length=1)


def _payload_prediksi(payload: dict) -> str:
    return PROMPT_PREDIKSI.replace(
        "{{PAYLOAD}}", json.dumps(payload, ensure_ascii=False)
    )


def _payload_profil(payload: dict) -> str:
    return PROMPT_PROFIL.replace(
        "{{PAYLOAD}}", json.dumps(payload, ensure_ascii=False)
    )


def _parse_json(content: str) -> dict:
    """JSON murni; toleransi pagar markdown bila model menambahkannya."""
    teks = content.strip()
    if teks.startswith("```"):
        teks = teks.strip("`")
        if teks.lower().startswith("json"):
            teks = teks[4:]
        teks = teks.strip()
    return json.loads(teks)


def _fallback_prediksi(agregat: dict) -> dict:
    """Narasi deterministik dari agregat bila LLM gagal."""
    pred = agregat.get("prediksi", {})
    total = pred.get("total_7_hari")
    layanan = pred.get("layanan_teratas") or []
    jadwal = agregat.get("jatuh_tempo", {})
    dist = agregat.get("distribusi", {})
    hari = agregat.get("antrean_hari_ini", {})

    if total is None:
        b1 = "Data prediksi belum tersedia."
    else:
        b1 = f"Proyeksi total kunjungan 7 hari ke depan: {total} kunjungan."
    if layanan:
        b2 = (
            "Layanan dengan prediksi tertinggi: "
            + ", ".join(f"{x['nama']} ({x['prediksi']})" for x in layanan[:3])
            + "."
        )
    else:
        b2 = "Belum ada layanan dominan pada data prediksi."
    b3 = (
        f"Pasien jatuh tempo minggu ini: {jadwal.get('total', 0)}"
        + (
            " ("
            + ", ".join(
                f"{x['nama']} {x['jumlah']}" for x in jadwal.get("per_layanan", [])
            )
            + ")."
            if jadwal.get("per_layanan")
            else "."
        )
    )
    if dist.get("rata_rata_harian") is None:
        d1 = "Data distribusi kunjungan belum tersedia."
    else:
        d1 = (
            f"Rata-rata kunjungan harian {dist['rata_rata_harian']} pasien/hari "
            f"(tahun {dist.get('tahun')})."
        )
    per_hari = dist.get("rata_rata_per_hari") or []
    if per_hari:
        tertinggi = max(per_hari, key=lambda x: x["average_visits"])
        terendah = min(per_hari, key=lambda x: x["average_visits"])
        d2 = (
            f"Hari tertinggi {tertinggi['label']} ({tertinggi['average_visits']}), "
            f"terendah {terendah['label']} ({terendah['average_visits']})."
        )
    else:
        d2 = "Belum ada data rata-rata per hari."
    bulan = dist.get("bulan_tertinggi")
    d3 = (
        f"Bulan tertinggi: {bulan['label']} ({bulan['visits']} kunjungan)."
        if bulan
        else "Belum ada pola bulanan yang dapat dilaporkan."
    )
    if hari:
        d3 += (
            f" Antrean hari ini: {hari.get('antre', 0)} antre, "
            f"{hari.get('diperiksa', 0)} diperiksa."
        )
    return {
        "ringkasan_prediksi_jatuh_tempo": [b1, b2, b3],
        "ringkasan_distribusi_statistik": [d1, d2, d3],
    }


def _fallback_profil(agregat: dict) -> dict:
    segmen = agregat.get("segmen_usia") or []
    obat = agregat.get("obat_teratas") or []
    if segmen:
        dominan = max(segmen, key=lambda s: s["jumlah_kunjungan"])
        b1 = (
            f"Segmen usia dominan: {dominan['segmen']} "
            f"({dominan['jumlah_kunjungan']} kunjungan, {dominan['persentase']}%)."
        )
        top = dominan.get("layanan_top3") or []
        b2 = (
            "Layanan teratas pada segmen ini: "
            + ", ".join(f"{x['nama']} ({x['jumlah']})" for x in top)
            + "."
            if top
            else "Belum ada layanan teratas pada segmen ini."
        )
    else:
        b1 = "Data profil usia belum tersedia."
        b2 = "Belum ada data layanan per segmen usia."
    b3 = (
        "Obat paling sering diberikan: "
        + ", ".join(f"{x['nama']} ({x['jumlah']})" for x in obat[:5])
        + "."
        if obat
        else "Belum ada data pemakaian obat."
    )
    return {"ringkasan_profil_obat": [b1, b2, b3]}


def _panggil_openrouter(prompt: str, settings) -> str:
    """Satu panggilan chat completion JSON-mode; raise bila gagal."""
    if not settings.openrouter_api_key:
        raise RuntimeError("api_key_kosong")
    headers = {
        "Authorization": f"Bearer {settings.openrouter_api_key}",
        "Content-Type": "application/json",
        "HTTP-Referer": settings.openrouter_http_referer or settings.public_base_url,
        "X-Title": settings.openrouter_title,
    }
    body = {
        "model": settings.openrouter_model,
        "messages": [{"role": "user", "content": prompt}],
        "response_format": {"type": "json_object"},
        "temperature": 0.2,
    }
    with httpx.Client(timeout=settings.openrouter_timeout_seconds) as client:
        resp = client.post(_OPENROUTER_URL, headers=headers, json=body)
        resp.raise_for_status()
        data = resp.json()
    return data["choices"][0]["message"]["content"]


def _ringkas(
    prompt: str, model_cls, fallback_fn, agregat: dict, settings
) -> tuple[dict, str, str | None]:
    """Coba LLM; bila gagal pakai fallback. Return (narasi, sumber, alasan)."""
    try:
        isi = _panggil_openrouter(prompt, settings)
        data = _parse_json(isi)
        narasi = model_cls(**data).model_dump()
        return narasi, "llm", None
    except (ValidationError, json.JSONDecodeError, KeyError, TypeError) as exc:
        return fallback_fn(agregat), "fallback", f"respons_tidak_valid: {exc}"
    except httpx.TimeoutException:
        return fallback_fn(agregat), "fallback", "timeout"
    except httpx.HTTPError as exc:
        return fallback_fn(agregat), "fallback", f"http_error: {exc}"
    except RuntimeError as exc:
        return fallback_fn(agregat), "fallback", str(exc)
    except Exception as exc:  # jaring pengaman: job tidak boleh mati karena LLM
        return fallback_fn(agregat), "fallback", f"error: {exc}"


# ---------- Agregat (tanpa PII) ----------

def _hitung_agregat(conn, hari_ini: date) -> tuple[dict, dict]:
    """Dua payload agregat: halaman 1 (prediksi) dan halaman 2 (profil)."""
    tahun = hari_ini.year
    awal_tahun = date(tahun, 1, 1)
    awal_minggu = hari_ini - timedelta(days=hari_ini.weekday())
    akhir_minggu = awal_minggu + timedelta(days=6)

    with conn.cursor() as cur:
        # --- prediksi: batch terakhir ---
        cur.execute(
            """
            SELECT f.target_date, s.kode, s.nama, f.predicted_count
            FROM forecasts f
            JOIN services s ON s.id = f.service_id
            WHERE f.generated_at = (SELECT max(generated_at) FROM forecasts)
            ORDER BY f.target_date, s.id
            """
        )
        rows = cur.fetchall()
        prediksi = None
        if rows:
            per_hari: dict = {}
            per_layanan: dict = {}
            for tgl, kode, _nama, nilai in rows:
                per_hari[str(tgl)] = round(per_hari.get(str(tgl), 0.0) + float(nilai), 2)
                per_layanan[kode] = per_layanan.get(kode, 0.0) + float(nilai)
            nama_per_kode = {r[1]: r[2] for r in rows}
            layanan_teratas = sorted(
                (
                    {
                        "kode": k,
                        "nama": nama_per_kode[k],
                        "prediksi": round(v, 2),
                    }
                    for k, v in per_layanan.items()
                ),
                key=lambda x: x["prediksi"],
                reverse=True,
            )[:3]
            prediksi = {
                "target_awal": min(per_hari),
                "target_akhir": max(per_hari),
                "total_7_hari": round(sum(per_hari.values()), 2),
                "per_hari": [
                    {"tanggal": k, "total": v} for k, v in sorted(per_hari.items())
                ],
                "layanan_teratas": layanan_teratas,
            }

        # --- jatuh tempo minggu berjalan (jumlah per layanan, tanpa nama) ---
        cur.execute(
            """
            WITH terbaru AS (
                SELECT DISTINCT ON (v.patient_id, v.service_id)
                       v.patient_id, v.service_id, m.next_control_date
                FROM medical_records m
                JOIN visits v ON v.id = m.visit_id
                WHERE m.is_recurring AND m.next_control_date IS NOT NULL
                ORDER BY v.patient_id, v.service_id, m.created_at DESC, m.id DESC
            )
            SELECT s.kode, s.nama, count(*)::int
            FROM terbaru t
            JOIN services s ON s.id = t.service_id
            WHERE t.next_control_date BETWEEN %(awal)s AND %(akhir)s
            GROUP BY s.kode, s.nama
            ORDER BY 3 DESC, 1
            """,
            {"awal": awal_minggu, "akhir": akhir_minggu},
        )
        jadwal_rows = cur.fetchall()
        jatuh_tempo = {
            "minggu_mulai": str(awal_minggu),
            "minggu_akhir": str(akhir_minggu),
            "total": sum(r[2] for r in jadwal_rows),
            "per_layanan": [
                {"kode": r[0], "nama": r[1], "jumlah": r[2]} for r in jadwal_rows
            ],
        }

        # --- distribusi tahun berjalan ---
        cur.execute(
            """
            SELECT extract(month FROM visit_date)::int, count(*)::int
            FROM visits
            WHERE status <> 'batal' AND visit_date BETWEEN %(awal)s AND %(akhir)s
            GROUP BY 1 ORDER BY 1
            """,
            {"awal": awal_tahun, "akhir": hari_ini},
        )
        bulan = dict(cur.fetchall())
        cur.execute(
            """
            SELECT extract(isodow FROM visit_date)::int, count(*)::int
            FROM visits
            WHERE status <> 'batal' AND visit_date BETWEEN %(awal)s AND %(akhir)s
            GROUP BY 1
            """,
            {"awal": awal_tahun, "akhir": hari_ini},
        )
        minggu = dict(cur.fetchall())
        cur.execute(
            """
            SELECT count(*)::int FROM clinic_closures
            WHERE sesi IS NULL AND tanggal BETWEEN %(awal)s AND %(akhir)s
            """,
            {"awal": awal_tahun, "akhir": hari_ini},
        )
        tutup = cur.fetchone()[0]
        total_tahun = sum(bulan.values())
        hari_berjalan = max((hari_ini - awal_tahun).days + 1 - tutup, 0)
        label_bulan = [
            "Jan", "Feb", "Mar", "Apr", "Mei", "Jun",
            "Jul", "Agu", "Sep", "Okt", "Nov", "Des",
        ]
        label_hari = {
            1: "Sen", 2: "Sel", 3: "Rab", 4: "Kam",
            5: "Jum", 6: "Sab", 7: "Min",
        }
        bulan_tertinggi = (
            max(
                (
                    {"bulan": b, "label": label_bulan[b - 1], "visits": bulan.get(b, 0)}
                    for b in range(1, 13)
                ),
                key=lambda x: x["visits"],
            )
            if total_tahun
            else None
        )
        distribusi = {
            "tahun": tahun,
            "total_kunjungan": total_tahun,
            "hari_berjalan": hari_berjalan,
            "rata_rata_harian": (
                round(total_tahun / hari_berjalan, 2) if hari_berjalan else 0.0
            ),
            "bulan": [
                {"bulan": b, "label": label_bulan[b - 1], "visits": bulan.get(b, 0)}
                for b in range(1, 13)
            ],
            "bulan_tertinggi": bulan_tertinggi,
            "rata_rata_per_hari": [
                {
                    "weekday": d,
                    "label": label_hari[d],
                    "average_visits": round(
                        minggu.get(d, 0) / max((hari_berjalan + 6) // 7, 1), 2
                    ),
                }
                for d in range(1, 8)
            ],
        }

        # --- antrean hari ini ---
        cur.execute(
            """
            SELECT count(*) FILTER (WHERE status = 'antre')::int,
                   count(*) FILTER (WHERE status = 'diperiksa')::int
            FROM visits WHERE visit_date = %(hari)s
            """,
            {"hari": hari_ini},
        )
        antre, diperiksa = cur.fetchone()
        antrean = {"antre": antre, "diperiksa": diperiksa}

        # --- profil: segmen usia + layanan top per segmen ---
        cur.execute(
            """
            WITH data AS (
                SELECT CASE
                           WHEN age(v.visit_date, p.tanggal_lahir) < interval '1 year' THEN 'Bayi'
                           WHEN age(v.visit_date, p.tanggal_lahir) < interval '14 years' THEN 'Anak'
                           ELSE 'Dewasa'
                       END AS segmen,
                       v.service_id
                FROM visits v JOIN patients p ON p.id = v.patient_id
                WHERE v.status <> 'batal' AND v.visit_date BETWEEN %(awal)s AND %(akhir)s
            ), total AS (
                SELECT segmen, count(*)::int AS jumlah FROM data GROUP BY segmen
            ), layanan AS (
                SELECT segmen, s.kode, s.nama, count(*)::int AS jumlah
                FROM data JOIN services s ON s.id = data.service_id
                GROUP BY segmen, s.kode, s.nama
            )
            SELECT t.segmen, t.jumlah, l.kode, l.nama, l.jumlah
            FROM total t
            LEFT JOIN LATERAL (
                SELECT kode, nama, jumlah FROM layanan
                WHERE layanan.segmen = t.segmen
                ORDER BY jumlah DESC, kode LIMIT 3
            ) l ON TRUE
            ORDER BY t.segmen, l.jumlah DESC NULLS LAST
            """,
            {"awal": awal_tahun, "akhir": hari_ini},
        )
        segmen_map: dict = {}
        for seg, jumlah, kode, nama, n in cur.fetchall():
            entri = segmen_map.setdefault(
                seg, {"segmen": seg, "jumlah_kunjungan": jumlah, "layanan_top3": []}
            )
            if kode:
                entri["layanan_top3"].append({"kode": kode, "nama": nama, "jumlah": n})
        total_semua = sum(v["jumlah_kunjungan"] for v in segmen_map.values())
        segmen_list = []
        for seg in ("Bayi", "Anak", "Dewasa"):
            entri = segmen_map.get(
                seg, {"segmen": seg, "jumlah_kunjungan": 0, "layanan_top3": []}
            )
            entri["persentase"] = (
                round(entri["jumlah_kunjungan"] / total_semua * 100, 2)
                if total_semua
                else 0.0
            )
            segmen_list.append(entri)

        # --- obat teratas ---
        cur.execute(
            """
            WITH ejaan AS (
                SELECT lower(btrim(nama)) AS kunci, btrim(nama) AS nama, count(*)::int AS n
                FROM medical_records m
                JOIN visits v ON v.id = m.visit_id
                CROSS JOIN LATERAL jsonb_array_elements_text(m.obat) AS nama
                WHERE v.visit_date BETWEEN %(awal)s AND %(akhir)s
                GROUP BY 1, 2
            ), pilih AS (
                SELECT DISTINCT ON (kunci) kunci, nama, n FROM ejaan
                ORDER BY kunci, n DESC, nama
            ), total AS (
                SELECT kunci, sum(n)::int AS jumlah FROM ejaan GROUP BY kunci
            )
            SELECT p.nama, t.jumlah
            FROM pilih p JOIN total t USING (kunci)
            ORDER BY t.jumlah DESC, p.nama LIMIT 6
            """,
            {"awal": awal_tahun, "akhir": hari_ini},
        )
        obat = [{"nama": r[0], "jumlah": r[1]} for r in cur.fetchall()]

    payload_1 = {
        "periode": {"dari": str(awal_tahun), "sampai": str(hari_ini)},
        "prediksi": prediksi,
        "jatuh_tempo": jatuh_tempo,
        "distribusi": distribusi,
        "antrean_hari_ini": antrean,
    }
    payload_2 = {
        "periode": {"dari": str(awal_tahun), "sampai": str(hari_ini)},
        "segmen_usia": segmen_list,
        "obat_teratas": obat,
    }
    return payload_1, payload_2


def _simpan(conn, batch: dict[str, tuple[str, str | None, dict]]) -> None:
    with conn.cursor() as cur:
        for scope, (sumber, model, narasi) in batch.items():
            cur.execute(
                """
                INSERT INTO llm_summaries (scope, sumber, model, narasi, generated_at)
                VALUES (%s, %s, %s, %s::jsonb, now())
                """,
                (scope, sumber, model, json.dumps(narasi, ensure_ascii=False)),
            )


def run(hari_ini: date | None = None, db_url: str | None = None) -> int:
    """Hitung agregat, panggil OpenRouter (atau fallback), simpan satu batch."""
    import psycopg

    settings = get_settings()
    tz = ZoneInfo(os.environ.get("TZ", settings.timezone))
    if hari_ini is None:
        hari_ini = datetime.now(tz).date()
    db_url = db_url or os.environ.get("DATABASE_URL", "").replace(
        "postgresql+asyncpg://", "postgresql://"
    )
    if not db_url:
        print("DATABASE_URL belum di-set", file=sys.stderr)
        return 2

    with psycopg.connect(db_url) as conn:
        payload_1, payload_2 = _hitung_agregat(conn, hari_ini)
        narasi_1, sumber_1, alasan_1 = _ringkas(
            _payload_prediksi(payload_1),
            NarasiPrediksi,
            _fallback_prediksi,
            payload_1,
            settings,
        )
        narasi_2, sumber_2, alasan_2 = _ringkas(
            _payload_profil(payload_2),
            NarasiProfil,
            _fallback_profil,
            payload_2,
            settings,
        )
        model = (
            settings.openrouter_model
            if (sumber_1 == "llm" or sumber_2 == "llm")
            else None
        )
        periode = payload_1["periode"]
        _simpan(
            conn,
            {
                "prediksi": (sumber_1, model, {**narasi_1, "periode": periode}),
                "profil": (sumber_2, model, {**narasi_2, "periode": periode}),
            },
        )

    print(
        f"insight selesai: prediksi={sumber_1} ({alasan_1 or 'ok'}), "
        f"profil={sumber_2} ({alasan_2 or 'ok'})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(run())
