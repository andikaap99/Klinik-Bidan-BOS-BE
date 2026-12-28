"""Entry point FastAPI.

Semua path di bawah /api/v1 (kontrak). Swagger UI: /api/v1/docs.
Cron job forecast dipasang terpisah (host cron), tidak di sini.
"""

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.openapi.utils import get_openapi

from app.core.config import get_settings
from app.core.errors import register_exception_handlers
from app.db import dispose_engine
from app.routers import api_router

logger = logging.getLogger(__name__)

_JWT_SECRET_DEFAULT = "dev-secret-ganti-di-env"


def _validate_prod_settings() -> None:
    """Cegah deployment prod dengan secret bawaan / kelemahan konfigurasi."""
    settings = get_settings()
    if settings.app_env != "prod":
        return
    if settings.jwt_secret == _JWT_SECRET_DEFAULT:
        raise RuntimeError(
            "JWT_SECRET masih memakai nilai bawaan dev; wajib diganti di .env sebelum prod."
        )


@asynccontextmanager
async def lifespan(app: FastAPI):
    _validate_prod_settings()
    logger.info("Aplikasi siap (env=%s)", get_settings().app_env)
    yield
    await dispose_engine()


_OPENAPI_DESCRIPTION = """
Backend **DSS Klinik Bersalin (BidanCare)**.

- Semua response berupa JSON object; error selalu `{ "code", "message" }`.
- Autentikasi: `Authorization: Bearer <access_token>` dari `POST /api/v1/login`
  (tanpa refresh token).
- Kontrak lengkap ada di `.agents/instructions/api_contract.md`.
- Tanggal `YYYY-MM-DD`; waktu ISO 8601 dengan `+07:00` (Asia/Jakarta).
""".strip()

_OPENAPI_TAGS = [
    {"name": "sistem", "description": "Health check server & database."},
    {
        "name": "auth",
        "description": "Register pasien, login, dan pengelolaan akun sendiri.",
    },
    {
        "name": "pasien",
        "description": (
            "Profil pasien milik akun (diri sendiri, bayi, anggota keluarga). "
            "Bidan hanya bisa membaca detail; data milik akun lain 404."
        ),
    },
    {
        "name": "layanan",
        "description": "Master layanan klinik (read-only, di-seed migrasi).",
    },
    {
        "name": "rekam medis",
        "description": (
            "Rekam medis SOAP per kunjungan (sekali simpan, tanpa edit). "
            "Bidan mengisi; pasien hanya melihat catatan untuk dirinya."
        ),
    },
    {
        "name": "analitik",
        "description": (
            "Analitik dashboard bidan (rule-based, dihitung saat request)."
        ),
    },
    {
        "name": "prediksi",
        "description": (
            "Prediksi kedatangan 7 hari per layanan (hasil job terjadwal; "
            "hanya bidan)."
        ),
    },
    {
        "name": "kunjungan",
        "description": (
            "Registrasi online, nomor antrean, estimasi, dan antrian aktif. "
            "Tidak ada pendaftaran walk-in."
        ),
    },
]

app = FastAPI(
    title="DSS Klinik Bersalin (BidanCare)",
    version="0.1.0",
    description=_OPENAPI_DESCRIPTION,
    openapi_tags=_OPENAPI_TAGS,
    lifespan=lifespan,
    docs_url="/api/v1/docs",
    redoc_url=None,
    openapi_url="/api/v1/openapi.json",
)

# CORS: origin diambil dari CORS_ORIGINS (.env, dipisah koma).
# allow_credentials=False karena JWT dikirim via header Authorization, bukan cookie.
app.add_middleware(
    CORSMiddleware,
    allow_origins=get_settings().cors_origin_list,
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
    max_age=86400,
)

register_exception_handlers(app)
app.include_router(api_router, prefix="/api/v1")


def _custom_openapi() -> dict:
    """OpenAPI dari kode + `servers` opsional untuk akses lewat tunnel/proxy."""
    if app.openapi_schema:
        return app.openapi_schema
    schema = get_openapi(
        title=app.title,
        version=app.version,
        description=app.description,
        routes=app.routes,
        tags=_OPENAPI_TAGS,
    )
    base_url = get_settings().public_base_url.strip()
    if base_url:
        schema["servers"] = [{"url": base_url.rstrip("/")}]
    app.openapi_schema = schema
    return schema


app.openapi = _custom_openapi
