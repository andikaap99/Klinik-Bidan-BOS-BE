"""Router Prediksi kedatangan 7 hari (kontrak 8.1)."""

from typing import Annotated

from fastapi import APIRouter, Depends, Query

from app.core.security import require_role
from app.db import SessionDep
from app.models import User
from app.schemas.common import FORBIDDEN, UNAUTHORIZED, VALIDATION
from app.schemas.predict import PrediksiResponse
from app.services import predict_service

BidanOnly = Annotated[User, Depends(require_role("bidan"))]

router = APIRouter(tags=["prediksi"])


@router.get(
    "/predict",
    response_model=PrediksiResponse,
    summary="Prediksi kedatangan 7 hari",
    responses={401: UNAUTHORIZED, 403: FORBIDDEN, 422: VALIDATION},
)
async def get_predictions(
    session: SessionDep,
    user: BidanOnly,
    # SMALLINT di DB; di luar rentang ini biar 422, bukan error 500 dari driver
    service_id: int | None = Query(default=None, ge=1, le=32767),
) -> PrediksiResponse:
    """Prediksi kedatangan harian 7 hari ke depan (kontrak 8.1).

    - Hanya **bidan**.
    - Dibaca dari batch terakhir tabel `forecasts` (hasil job terjadwal;
      aplikasi tidak memicu prediksi).
    - `service_id` opsional: membatasi `layanan` pada satu layanan; `total`
      tetap jumlah `predicted_count` layanan yang dikembalikan.
    - Jika job belum pernah berjalan: `generated_at` null dan `data` kosong.
    """
    data = await predict_service.get_predictions(session, service_id=service_id)
    return PrediksiResponse(**data)
