"""Prediksi kedatangan 7 hari (kontrak 8.1).

Hanya membaca tabel `forecasts` hasil job terjadwal; aplikasi tidak memicu
prediksi.
"""

from datetime import date

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Forecast, Service


async def get_predictions(
    session: AsyncSession, *, service_id: int | None = None
) -> dict:
    """Batch prediksi terakhir, dikelompokkan per tanggal target.

    - Belum ada batch: `generated_at` None, `data` kosong.
    - `service_id` memfilter `layanan`; `total` = jumlah layanan yang
      dikembalikan pada tanggal tersebut.
    """
    generated_at = await session.scalar(select(func.max(Forecast.generated_at)))
    if generated_at is None:
        return {"generated_at": None, "data": []}

    stmt = (
        select(
            Forecast.target_date,
            Service.id,
            Service.kode,
            Service.nama,
            Forecast.predicted_count,
        )
        .join(Service, Service.id == Forecast.service_id)
        .where(Forecast.generated_at == generated_at)
        .order_by(Forecast.target_date, Service.id)
    )
    if service_id is not None:
        stmt = stmt.where(Forecast.service_id == service_id)

    rows = (await session.execute(stmt)).all()
    per_hari: dict[date, list[dict]] = {}
    for target_date, sid, kode, nama, predicted_count in rows:
        per_hari.setdefault(target_date, []).append(
            {
                "service_id": sid,
                "kode": kode,
                "nama": nama,
                "predicted_count": round(float(predicted_count), 2),
            }
        )
    data = [
        {
            "target_date": tgl,
            "total": round(sum(item["predicted_count"] for item in items), 2),
            "layanan": items,
        }
        for tgl, items in per_hari.items()
    ]
    return {"generated_at": generated_at, "data": data}
