"""Router Antrian Aktif (kontrak §6.7). Khusus bidan."""

from datetime import date, datetime
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Query

from app.core.config import get_settings
from app.core.security import require_role
from app.db import SessionDep
from app.models import User
from app.schemas.common import FORBIDDEN, UNAUTHORIZED, VALIDATION
from app.schemas.queue import QueueResponse
from app.services import visit_service

router = APIRouter(tags=["kunjungan"])

BidanOnly = Annotated[User, Depends(require_role("bidan"))]


@router.get(
    "/queue",
    response_model=QueueResponse,
    summary="Antrian aktif (bidan)",
    responses={401: UNAUTHORIZED, 403: FORBIDDEN, 422: VALIDATION},
)
async def get_queue(
    session: SessionDep,
    user: BidanOnly,
    visit_date: Annotated[date | None, Query()] = None,
    sesi: Annotated[Literal["pagi_siang", "sore_malam"] | None, Query()] = None,
) -> QueueResponse:
    """Antrian aktif pada satu tanggal + sesi (kontrak 6.7). Khusus bidan.

    - `visit_date` default **hari ini** (zona Asia/Jakarta).
    - `sesi` default **`pagi_siang`** (bila tidak dikirim).
    - `sedang_diperiksa` = kunjungan berstatus `diperiksa` (atau `null`).
    - `items` = kunjungan `antre` urut nomor antrean, dengan `estimasi_menit`
      dari antrean di depannya.

    Kunjungan `selesai`/`batal` tidak ditampilkan.
    """
    tanggal = visit_date or datetime.now(ZoneInfo(get_settings().timezone)).date()
    sesi_final = sesi or "pagi_siang"
    data = await visit_service.get_queue(session, tanggal, sesi_final)
    return QueueResponse(**data)
