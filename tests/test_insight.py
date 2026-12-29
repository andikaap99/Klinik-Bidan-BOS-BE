"""Tests job insight (OpenRouter) + endpoint GET /analytics/insight/*."""

import json
from datetime import datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import httpx
import pytest
from sqlalchemy import delete

from app.db import get_session_factory
from app.jobs import insight as job
from app.models import LlmSummary

pytestmark = pytest.mark.asyncio

TZ = ZoneInfo("Asia/Jakarta")

_AGREGAT_PREDIKSI = {
    "periode": {"dari": "2026-01-01", "sampai": "2026-12-28"},
    "prediksi": {
        "target_awal": "2026-12-29",
        "target_akhir": "2027-01-04",
        "total_7_hari": 21.0,
        "per_hari": [{"tanggal": "2026-12-29", "total": 3.0}],
        "layanan_teratas": [
            {"kode": "IBU_HAMIL", "nama": "Pemeriksaan Ibu Hamil", "prediksi": 9.0}
        ],
    },
    "jatuh_tempo": {
        "minggu_mulai": "2026-12-28",
        "minggu_akhir": "2027-01-03",
        "total": 2,
        "per_layanan": [{"kode": "KB", "nama": "Pelayanan KB", "jumlah": 2}],
    },
    "distribusi": {
        "tahun": 2026,
        "total_kunjungan": 7,
        "hari_berjalan": 362,
        "rata_rata_harian": 0.02,
        "bulan": [{"bulan": 12, "label": "Des", "visits": 7}],
        "bulan_tertinggi": {"bulan": 12, "label": "Des", "visits": 7},
        "rata_rata_per_hari": [
            {"weekday": 1, "label": "Sen", "average_visits": 0.02},
            {"weekday": 2, "label": "Sel", "average_visits": 0.06},
        ],
    },
    "antrean_hari_ini": {"antre": 0, "diperiksa": 0},
}

_AGREGAT_PROFIL = {
    "periode": {"dari": "2026-01-01", "sampai": "2026-12-28"},
    "segmen_usia": [
        {
            "segmen": "Dewasa",
            "jumlah_kunjungan": 5,
            "persentase": 71.43,
            "layanan_top3": [{"kode": "KB", "nama": "Pelayanan KB", "jumlah": 3}],
        }
    ],
    "obat_teratas": [{"nama": "Lecozine", "jumlah": 2}],
}


def _settings(**kw) -> SimpleNamespace:
    dasar = dict(
        openrouter_api_key="kunci-uji",
        openrouter_model="model-uji",
        openrouter_http_referer="https://contoh.test",
        openrouter_title="DSS Uji",
        openrouter_timeout_seconds=5,
        public_base_url="",
    )
    dasar.update(kw)
    return SimpleNamespace(**dasar)


def _respons_openrouter(isi: str, status: int = 200) -> httpx.Response:
    return httpx.Response(
        status,
        json={"choices": [{"message": {"content": isi}}]},
        request=httpx.Request("POST", "https://openrouter.ai/api/v1/chat/completions"),
    )


# ---------- Parsing & fallback ----------


async def test_parse_json_murni_dan_berpagar() -> None:
    assert job._parse_json('{"a": 1}') == {"a": 1}
    assert job._parse_json('```json\n{"a": 1}\n```') == {"a": 1}
    with pytest.raises(json.JSONDecodeError):
        job._parse_json("bukan json")


async def test_llm_valid_dipakai(monkeypatch) -> None:
    isi = json.dumps(
        {
            "ringkasan_prediksi_jatuh_tempo": ["proyeksi 21 kunjungan"],
            "ringkasan_distribusi_statistik": ["rata-rata 0,02/hari"],
        }
    )
    dipanggil = []

    def _post(self, url, **kw):
        dipanggil.append((url, kw))
        return _respons_openrouter(isi)

    monkeypatch.setattr(httpx.Client, "post", _post)
    narasi, sumber, alasan = job._ringkas(
        "prompt", job.NarasiPrediksi, job._fallback_prediksi, _AGREGAT_PREDIKSI, _settings()
    )
    assert sumber == "llm" and alasan is None
    assert narasi["ringkasan_prediksi_jatuh_tempo"] == ["proyeksi 21 kunjungan"]

    # Header & body OpenRouter
    url, kw = dipanggil[0]
    assert url == "https://openrouter.ai/api/v1/chat/completions"
    assert kw["headers"]["Authorization"] == "Bearer kunci-uji"
    assert kw["headers"]["HTTP-Referer"] == "https://contoh.test"
    assert kw["headers"]["X-Title"] == "DSS Uji"
    assert kw["json"]["model"] == "model-uji"
    assert kw["json"]["response_format"] == {"type": "json_object"}


async def test_llm_json_rusak_atau_skema_salah_fallback(monkeypatch) -> None:
    for isi in ("{tidak valid", json.dumps({"key_salah": ["x"]})):
        monkeypatch.setattr(
            httpx.Client, "post", lambda self, url, _isi=isi, **kw: _respons_openrouter(_isi)
        )
        narasi, sumber, alasan = job._ringkas(
            "prompt",
            job.NarasiPrediksi,
            job._fallback_prediksi,
            _AGREGAT_PREDIKSI,
            _settings(),
        )
        assert sumber == "fallback"
        assert "respons_tidak_valid" in alasan
        assert len(narasi["ringkasan_prediksi_jatuh_tempo"]) == 3
        assert "21" in narasi["ringkasan_prediksi_jatuh_tempo"][0]


async def test_llm_timeout_dan_http_error_fallback(monkeypatch) -> None:
    def _timeout(self, url, **kw):
        raise httpx.ReadTimeout("timeout", request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx.Client, "post", _timeout)
    narasi, sumber, alasan = job._ringkas(
        "prompt", job.NarasiProfil, job._fallback_profil, _AGREGAT_PROFIL, _settings()
    )
    assert sumber == "fallback" and alasan == "timeout"
    assert "Dewasa" in narasi["ringkasan_profil_obat"][0]

    def _error(self, url, **kw):
        return _respons_openrouter("", status=502)

    monkeypatch.setattr(httpx.Client, "post", _error)
    _, sumber2, alasan2 = job._ringkas(
        "prompt", job.NarasiProfil, job._fallback_profil, _AGREGAT_PROFIL, _settings()
    )
    assert sumber2 == "fallback" and alasan2.startswith("http_error")


async def test_api_key_kosong_tanpa_panggilan_jaringan(monkeypatch) -> None:
    def _tidak_boleh(self, url, **kw):
        raise AssertionError("tidak boleh memanggil jaringan")

    monkeypatch.setattr(httpx.Client, "post", _tidak_boleh)
    _, sumber, alasan = job._ringkas(
        "prompt",
        job.NarasiPrediksi,
        job._fallback_prediksi,
        _AGREGAT_PREDIKSI,
        _settings(openrouter_api_key=""),
    )
    assert sumber == "fallback" and alasan == "api_key_kosong"


# ---------- Privasi: payload hanya agregat ----------


async def test_prompt_hanya_agregat_tanpa_pii() -> None:
    prompt_1 = job._payload_prediksi(_AGREGAT_PREDIKSI)
    prompt_2 = job._payload_profil(_AGREGAT_PROFIL)

    def _kunci_json(prompt: str) -> set[str]:
        """Ambil blok JSON payload di antara 'JSON berikut:' dan 'Kembalikan'."""
        isi = prompt.split("JSON berikut:", 1)[1].split("Kembalikan", 1)[0].strip()
        return set(json.loads(isi).keys())

    for prompt in (prompt_1, prompt_2):
        assert "{{PAYLOAD}}" not in prompt
        for terlarang in (
            "nama_lengkap",
            "no_rm",
            "nik",
            "nomor_wa",
            "alamat",
            "patient_id",
            "keluhan",
            "id",
        ):
            assert terlarang not in _kunci_json(prompt), terlarang
    assert '"total_7_hari": 21.0' in prompt_1
    assert '"nama": "Lecozine"' in prompt_2


# ---------- Endpoint GET ----------


@pytest.fixture
async def bersih_summary():
    async def _clean() -> None:
        async with get_session_factory()() as session:
            async with session.begin():
                await session.execute(delete(LlmSummary))

    await _clean()
    yield
    await _clean()


async def test_insight_belum_ada_batch(client, bidan_token, bersih_summary) -> None:
    bidan = {"Authorization": f"Bearer {bidan_token}"}
    for path, kunci in (
        ("/analytics/insight/prediksi", "ringkasan_prediksi_jatuh_tempo"),
        ("/analytics/insight/profil", "ringkasan_profil_obat"),
    ):
        res = await client.get(path, headers=bidan)
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["generated_at"] is None
        assert body["sumber"] is None
        assert body[kunci] == []


async def test_insight_baca_batch_terbaru(
    client, bidan_token, bersih_summary
) -> None:
    lama = datetime(2026, 12, 21, 0, 0, tzinfo=TZ)
    baru = datetime(2026, 12, 28, 0, 0, tzinfo=TZ)
    async with get_session_factory()() as session:
        async with session.begin():
            for scope, sumber, gen, narasi in (
                (
                    "prediksi",
                    "llm",
                    lama,
                    {"ringkasan_prediksi_jatuh_tempo": ["lama"]},
                ),
                (
                    "prediksi",
                    "fallback",
                    baru,
                    {
                        "ringkasan_prediksi_jatuh_tempo": ["baru"],
                        "ringkasan_distribusi_statistik": ["statistik"],
                        "periode": {"dari": "2026-01-01", "sampai": "2026-12-28"},
                    },
                ),
                (
                    "profil",
                    "llm",
                    baru,
                    {
                        "ringkasan_profil_obat": ["profil baru"],
                        "periode": {"dari": "2026-01-01", "sampai": "2026-12-28"},
                    },
                ),
            ):
                session.add(
                    LlmSummary(scope=scope, sumber=sumber, narasi=narasi, generated_at=gen)
                )

    bidan = {"Authorization": f"Bearer {bidan_token}"}
    res = await client.get("/analytics/insight/prediksi", headers=bidan)
    body = res.json()
    assert set(body) == {
        "generated_at",
        "sumber",
        "periode",
        "ringkasan_prediksi_jatuh_tempo",
        "ringkasan_distribusi_statistik",
    }
    assert body["generated_at"] == "2026-12-28T00:00:00+07:00"
    assert body["sumber"] == "fallback"
    assert body["ringkasan_prediksi_jatuh_tempo"] == ["baru"]
    assert body["ringkasan_distribusi_statistik"] == ["statistik"]
    assert body["periode"] == {"dari": "2026-01-01", "sampai": "2026-12-28"}

    profil = await client.get("/analytics/insight/profil", headers=bidan)
    assert profil.json()["ringkasan_profil_obat"] == ["profil baru"]
    assert profil.json()["sumber"] == "llm"


async def test_insight_akses(client, pasien_account) -> None:
    assert (await client.get("/analytics/insight/prediksi")).status_code == 401
    assert (await client.get("/analytics/insight/profil")).status_code == 401
    for path in ("/analytics/insight/prediksi", "/analytics/insight/profil"):
        res = await client.get(path, headers=pasien_account["headers"])
        assert res.status_code == 403
        assert res.json()["code"] == "FORBIDDEN"
