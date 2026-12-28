"""Tests GET /predict (kontrak 8.1)."""

from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy import delete

from app.db import get_session_factory
from app.models import Forecast

pytestmark = pytest.mark.asyncio

TZ = timezone(timedelta(hours=7))
D1 = date(2026, 12, 28)
D2 = date(2026, 12, 29)


@pytest.fixture
async def bersih_forecast():
    async def _clean() -> None:
        async with get_session_factory()() as session:
            async with session.begin():
                await session.execute(delete(Forecast))

    await _clean()
    yield
    await _clean()


async def _tambah_batch(
    rows: list[tuple[date, int, float]], generated_at: datetime
) -> None:
    async with get_session_factory()() as session:
        async with session.begin():
            for target_date, service_id, count in rows:
                session.add(
                    Forecast(
                        target_date=target_date,
                        service_id=service_id,
                        predicted_count=count,
                        generated_at=generated_at,
                    )
                )


async def test_predict_belum_ada_job(client, bidan_token, bersih_forecast) -> None:
    res = await client.get(
        "/predict", headers={"Authorization": f"Bearer {bidan_token}"}
    )
    assert res.status_code == 200, res.text
    assert res.json() == {"generated_at": None, "data": []}


async def test_predict_group_total_dan_filter(
    client, bidan_token, service_ids, bersih_forecast
) -> None:
    generated = datetime(2026, 12, 28, 2, 0, tzinfo=TZ)
    await _tambah_batch(
        [
            (D1, service_ids["IBU_HAMIL"], 6.20),
            (D1, service_ids["IMUNISASI"], 3.10),
            (D2, service_ids["IBU_HAMIL"], 4.00),
            (D2, service_ids["IMUNISASI"], 2.00),
        ],
        generated,
    )
    bidan = {"Authorization": f"Bearer {bidan_token}"}

    res = await client.get("/predict", headers=bidan)
    assert res.status_code == 200, res.text
    body = res.json()
    assert set(body) == {"generated_at", "data"}
    assert body["generated_at"] == "2026-12-28T02:00:00+07:00"
    assert [d["target_date"] for d in body["data"]] == ["2026-12-28", "2026-12-29"]

    hari1 = body["data"][0]
    assert set(hari1) == {"target_date", "total", "layanan"}
    assert hari1["total"] == 9.3
    assert [x["service_id"] for x in hari1["layanan"]] == sorted(
        [service_ids["IBU_HAMIL"], service_ids["IMUNISASI"]]
    )
    for item in hari1["layanan"]:
        assert set(item) == {"service_id", "kode", "nama", "predicted_count"}

    # Filter satu layanan: `layanan` tinggal satu, total = nilainya
    res_f = await client.get(
        f"/predict?service_id={service_ids['IBU_HAMIL']}", headers=bidan
    )
    assert res_f.status_code == 200
    data_f = res_f.json()["data"]
    assert [d["total"] for d in data_f] == [6.2, 4.0]
    assert all(len(d["layanan"]) == 1 for d in data_f)

    # service_id tidak ada -> data kosong, generated_at tetap terisi
    res_x = await client.get("/predict?service_id=999", headers=bidan)
    assert res_x.status_code == 200
    assert res_x.json()["data"] == []
    assert res_x.json()["generated_at"] is not None


async def test_predict_pilih_batch_terbaru(
    client, bidan_token, service_ids, bersih_forecast
) -> None:
    lama = datetime(2026, 12, 27, 2, 0, tzinfo=TZ)
    baru = datetime(2026, 12, 28, 2, 0, tzinfo=TZ)
    await _tambah_batch([(D1, service_ids["KB"], 1.0)], lama)
    await _tambah_batch([(D1, service_ids["KB"], 5.5)], baru)

    res = await client.get(
        "/predict", headers={"Authorization": f"Bearer {bidan_token}"}
    )
    body = res.json()
    assert body["generated_at"] == "2026-12-28T02:00:00+07:00"
    assert body["data"][0]["total"] == 5.5


async def test_predict_akses_dan_validasi(
    client, pasien_account, bersih_forecast
) -> None:
    assert (await client.get("/predict")).status_code == 401

    res_pasien = await client.get("/predict", headers=pasien_account["headers"])
    assert res_pasien.status_code == 403
    assert res_pasien.json()["code"] == "FORBIDDEN"


async def test_predict_service_id_tidak_valid_422(
    client, bidan_token, bersih_forecast
) -> None:
    bidan = {"Authorization": f"Bearer {bidan_token}"}
    for nilai in ("abc", "99999", "0"):
        res = await client.get(f"/predict?service_id={nilai}", headers=bidan)
        assert res.status_code == 422, nilai
        assert res.json()["code"] == "VALIDATION_ERROR"
