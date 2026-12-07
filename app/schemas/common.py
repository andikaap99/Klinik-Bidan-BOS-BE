"""Skema bersama untuk dokumentasi OpenAPI.

Error di seluruh API memakai envelope kontrak `{code, message}` (lihat
api_contract.md §1). Model ini dipakai di `responses=` tiap router supaya
Swagger UI menampilkan bentuk error yang benar — bukan `HTTPValidationError`
bawaan FastAPI yang tidak pernah dikirim aplikasi.
"""

from datetime import datetime
from typing import Annotated
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field, PlainSerializer

from app.core.config import get_settings


def _to_local_iso(value: datetime) -> str:
    """Timestamp ISO 8601 dengan offset zona aplikasi (kontrak §1: `+07:00`).

    PostgreSQL/asyncpg mengembalikan `timestamptz` sebagai UTC (`...Z`),
    padahal kontrak mewajibkan waktu Asia/Jakarta.
    """
    if value.tzinfo is None:
        value = value.replace(tzinfo=ZoneInfo("UTC"))
    return value.astimezone(ZoneInfo(get_settings().timezone)).isoformat()


# Tipe datetime untuk response: selalu diserialisasi ke zona aplikasi.
LocalDatetime = Annotated[datetime, PlainSerializer(_to_local_iso, return_type=str)]


class ErrorResponse(BaseModel):
    """Envelope error kontrak: selalu JSON object `{code, message}`."""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {"code": "VALIDATION_ERROR", "message": "Isi request tidak valid"},
                {
                    "code": "VISIT_DUPLICATE",
                    "message": "Pasien sudah terdaftar pada layanan ini di tanggal tersebut",
                },
            ]
        }
    )

    code: str = Field(description="Kode error kontrak, mis. VISIT_DUPLICATE")
    message: str = Field(description="Pesan yang aman ditampilkan ke pengguna")


def error_response(description: str, code: str, message: str) -> dict:
    """Satu entri `responses=` FastAPI: model ErrorResponse + contoh nyata."""
    return {
        "model": ErrorResponse,
        "description": description,
        "content": {
            "application/json": {"example": {"code": code, "message": message}}
        },
    }


def error_examples(description: str, examples: dict[str, dict]) -> dict:
    """Entri `responses=` dengan beberapa contoh (mis. beberapa kode 409)."""
    return {
        "model": ErrorResponse,
        "description": description,
        "content": {"application/json": {"examples": examples}},
    }


# ---------- Respons error yang berulang ----------

# Pesan di bawah SAMA PERSIS dengan yang dikirim implementasi (dijaga oleh
# tests/test_openapi.py), supaya contoh di Swagger tidak menyesatkan.

UNAUTHORIZED = error_examples(
    "Belum login atau token tidak valid/kedaluwarsa",
    {
        "tanpa_header": {
            "summary": "Header Authorization tidak dikirim",
            "value": {
                "code": "INVALID_CREDENTIALS",
                "message": "Header Authorization: Bearer <access_token> wajib ada",
            },
        },
        "token_rusak": {
            "summary": "Token tidak valid",
            "value": {"code": "INVALID_CREDENTIALS", "message": "Token tidak valid"},
        },
        "token_kedaluwarsa": {
            "summary": "Token kedaluwarsa",
            "value": {
                "code": "TOKEN_EXPIRED",
                "message": "Token kedaluwarsa, silakan login ulang",
            },
        },
    },
)
TOKEN_EXPIRED = error_response(
    "Token kedaluwarsa, pengguna harus login ulang",
    "TOKEN_EXPIRED",
    "Token kedaluwarsa, silakan login ulang",
)
# Role tidak diizinkan memakai endpoint (dari dependency require_role)
FORBIDDEN = error_response(
    "Role tidak diizinkan memakai endpoint ini",
    "FORBIDDEN",
    "Role tidak diizinkan untuk endpoint ini",
)
# 403 dengan sebab lain: password lama salah (POST /me/password)
FORBIDDEN_PASSWORD = error_response(
    "Password lama tidak cocok",
    "FORBIDDEN",
    "Password lama tidak sesuai",
)
NOT_FOUND = error_response(
    "Data tidak ada atau milik akun lain (sengaja sama)",
    "NOT_FOUND",
    "Data tidak ditemukan",
)
PATIENT_NOT_FOUND = error_response(
    "Profil pasien tidak ada atau milik akun lain",
    "NOT_FOUND",
    "Pasien tidak ditemukan",
)
VISIT_NOT_FOUND = error_response(
    "Kunjungan tidak ada atau milik akun lain",
    "NOT_FOUND",
    "Kunjungan tidak ditemukan",
)
SERVICE_NOT_FOUND = error_response(
    "Layanan tidak ada di master layanan",
    "NOT_FOUND",
    "Layanan tidak ditemukan",
)
VALIDATION = error_response(
    "Isi request tidak valid (field wajib, format, atau nilai enum)",
    "VALIDATION_ERROR",
    "Isi request tidak valid",
)