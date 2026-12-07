"""Skema request/response area Auth & Akun (kontrak bagian 2-3).

Seluruh response adalah JSON object. Register 201 memakai bentuk ringkas
tanpa nomor_wa sesuai contoh kontrak; /me memakai objek Akun lengkap.
"""

import uuid

from pydantic import BaseModel, ConfigDict, Field

# Variasi nomor WA Indonesia yang diterima: 08..., 62..., +62... (8-20 digit)
_WA_PATTERN = r"^(\+62|62|0)8[0-9]{8,12}$"

# Kontrak tidak menetapkan aturan password; minimum 8 dipilih agar bukan trivial
_PWD_MIN = 8


class RegisterRequest(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "nama_lengkap": "Siti Aminah",
                    "nomor_wa": "081234567890",
                    "username": "siti95",
                    "password": "rahasia123",
                }
            ]
        }
    )

    nama_lengkap: str = Field(min_length=1, max_length=100)
    nomor_wa: str | None = Field(default=None, pattern=_WA_PATTERN)
    username: str = Field(min_length=3, max_length=50)
    password: str = Field(min_length=_PWD_MIN, max_length=200)


class RegisterResponse(BaseModel):
    """Bentuk ringkas sesuai contoh kontrak (tanpa nomor_wa)."""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "id": "3f2c9a52-0000-0000-0000-000000000001",
                    "username": "siti95",
                    "nama_lengkap": "Siti Aminah",
                    "role": "pasien",
                }
            ]
        }
    )

    id: uuid.UUID
    username: str
    nama_lengkap: str
    role: str


class LoginRequest(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "examples": [{"username": "siti95", "password": "rahasia123"}]
        }
    )

    username: str
    password: str


class AuthUser(BaseModel):
    """Objek Akun (dipakai di login dan /me)."""

    model_config = ConfigDict(
        from_attributes=True,
        json_schema_extra={
            "examples": [
                {
                    "id": "3f2c9a52-0000-0000-0000-000000000001",
                    "username": "siti95",
                    "nama_lengkap": "Siti Aminah",
                    "nomor_wa": "081234567890",
                    "role": "pasien",
                }
            ]
        },
    )

    id: uuid.UUID
    username: str
    nama_lengkap: str
    nomor_wa: str | None
    role: str


class LoginResponse(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "access_token": "eyJhbGciOi...",
                    "token_type": "bearer",
                    "expires_in": 3600,
                    "user": {
                        "id": "3f2c9a52-0000-0000-0000-000000000001",
                        "username": "siti95",
                        "nama_lengkap": "Siti Aminah",
                        "nomor_wa": "081234567890",
                        "role": "pasien",
                    },
                }
            ]
        }
    )

    access_token: str
    token_type: str = "bearer"
    expires_in: int
    user: AuthUser


class MeUpdate(BaseModel):
    """PATCH /me — hanya nama_lengkap dan nomor_wa yang boleh berubah."""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [{"nama_lengkap": "Siti Aminah", "nomor_wa": "081234567890"}]
        }
    )

    nama_lengkap: str | None = Field(default=None, min_length=1, max_length=100)
    nomor_wa: str | None = Field(default=None, pattern=_WA_PATTERN)


class PasswordChange(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {"password_lama": "rahasia123", "password_baru": "rahasia456"}
            ]
        }
    )

    password_lama: str
    password_baru: str = Field(min_length=_PWD_MIN, max_length=200)


class MessageResponse(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "examples": [{"message": "Password berhasil diubah"}]
        }
    )

    message: str
