"""Router Auth & Akun (kontrak bagian 3): /register, /login, /me, /me/password."""

from fastapi import APIRouter

from app.core.security import CurrentUser
from app.db import SessionDep
from app.schemas.auth import (
    AuthUser,
    LoginRequest,
    LoginResponse,
    MessageResponse,
    MeUpdate,
    PasswordChange,
    RegisterRequest,
    RegisterResponse,
)
from app.schemas.common import (
    FORBIDDEN_PASSWORD,
    UNAUTHORIZED,
    VALIDATION,
    error_response,
)
from app.services import auth_service

_USERNAME_TAKEN = error_response(
    "Username sudah dipakai akun lain (tidak peka huruf besar/kecil)",
    "USERNAME_TAKEN",
    "Username sudah dipakai, pilih yang lain",
)
_INVALID_CREDENTIALS = error_response(
    "Username atau password salah (pesan tidak membedakan keduanya)",
    "INVALID_CREDENTIALS",
    "Username atau password salah",
)

router = APIRouter(tags=["auth"])


@router.post(
    "/register",
    response_model=RegisterResponse,
    status_code=201,
    summary="Register akun pasien",
    responses={409: _USERNAME_TAKEN, 422: VALIDATION},
)
async def register(payload: RegisterRequest, session: SessionDep) -> RegisterResponse:
    """Publik. Satu-satunya cara membuat akun pasien (role selalu pasien)."""
    user = await auth_service.register_account(session, payload)
    return RegisterResponse(
        id=user.id,
        username=user.username,
        nama_lengkap=user.nama_lengkap,
        role=user.role,
    )


@router.post(
    "/login",
    response_model=LoginResponse,
    summary="Login dan dapatkan access token",
    responses={401: _INVALID_CREDENTIALS, 422: VALIDATION},
)
async def login(payload: LoginRequest, session: SessionDep) -> LoginResponse:
    """Publik. Mengembalikan access_token (tanpa refresh token, sesuai arsitektur)."""
    user = await auth_service.authenticate(session, payload.username, payload.password)
    token, expires_in = auth_service.issue_token(user)
    return LoginResponse(
        access_token=token,
        token_type="bearer",
        expires_in=expires_in,
        user=AuthUser.model_validate(user),
    )


@router.get(
    "/me",
    response_model=AuthUser,
    summary="Lihat akun sendiri",
    responses={401: UNAUTHORIZED},
)
async def me(user: CurrentUser) -> AuthUser:
    """Semua role. Rincian akun sendiri."""
    return AuthUser.model_validate(user)


@router.patch(
    "/me",
    response_model=AuthUser,
    summary="Ubah nama / nomor WA akun sendiri",
    responses={401: UNAUTHORIZED, 422: VALIDATION},
)
async def update_me(
    payload: MeUpdate, user: CurrentUser, session: SessionDep
) -> AuthUser:
    """Semua role. Hanya nama_lengkap / nomor_wa; username dan role tak bisa diubah."""
    updated = await auth_service.update_profile(session, user, payload)
    return AuthUser.model_validate(updated)


@router.post(
    "/me/password",
    response_model=MessageResponse,
    summary="Ganti password sendiri",
    responses={
        200: {
            "description": "Password berhasil diubah",
            "content": {
                "application/json": {"example": {"message": "Password berhasil diubah"}}
            },
        },
        401: UNAUTHORIZED,
        403: FORBIDDEN_PASSWORD,
        422: VALIDATION,
    },
)
async def change_password(
    payload: PasswordChange, user: CurrentUser, session: SessionDep
) -> MessageResponse:
    """Semua role. Satu-satunya cara pengguna mengganti password sendiri."""
    await auth_service.change_password(session, user, payload)
    return MessageResponse(message="Password berhasil diubah")
