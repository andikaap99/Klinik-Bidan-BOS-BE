"""Penjaga keselarasan OpenAPI dengan implementasi (Jira 2.4.3).

Spesifikasi dihasilkan FastAPI dari kode; test ini memastikan yang tampil di
Swagger UI tidak menyimpang dari perilaku nyata (envelope error kontrak,
endpoint terdaftar, contoh response tersedia).
"""

import pytest

pytestmark = pytest.mark.asyncio

EXPECTED_PATHS = {
    "/api/v1/health",
    "/api/v1/register",
    "/api/v1/login",
    "/api/v1/me",
    "/api/v1/me/password",
    "/api/v1/services",
    "/api/v1/patients",
    "/api/v1/patients/{patient_id}",
    "/api/v1/visits",
    "/api/v1/visits/{visit_id}/cancel",
}


@pytest.fixture
async def spec(client) -> dict:
    # base_url client sudah http://test/api/v1
    res = await client.get("/openapi.json")
    assert res.status_code == 200, res.text
    return res.json()


async def test_spec_memuat_semua_endpoint_yang_ada(spec) -> None:
    assert set(spec["paths"]) == EXPECTED_PATHS
    assert spec["info"]["title"].startswith("DSS Klinik Bersalin")
    # Tag metadata tampil di Swagger (bukan tag liar tanpa deskripsi)
    tag_names = {tag["name"] for tag in spec.get("tags", [])}
    assert {"sistem", "auth", "pasien", "layanan", "kunjungan"} <= tag_names


async def test_422_memakai_envelope_kontrak(spec) -> None:
    """Aplikasi mengirim {code, message}, bukan HTTPValidationError bawaan."""
    assert "HTTPValidationError" not in spec["components"]["schemas"]
    assert "ValidationError" not in spec["components"]["schemas"]
    for path, ops in spec["paths"].items():
        for method, op in ops.items():
            punya_input = bool(op.get("requestBody") or op.get("parameters"))
            if not punya_input:
                continue
            assert "422" in op["responses"], f"{method.upper()} {path} tanpa 422"
            schema = op["responses"]["422"]["content"]["application/json"]["schema"]
            assert schema.get("$ref") == "#/components/schemas/ErrorResponse", (
                f"{method.upper()} {path} memakai skema 422 yang salah: {schema}"
            )


async def test_endpoint_terproteksi_mendokumentasikan_401(spec) -> None:
    for path, ops in spec["paths"].items():
        for method, op in ops.items():
            if op.get("security"):
                assert "401" in op["responses"], f"{method.upper()} {path} tanpa 401"


async def test_booking_mendokumentasikan_semua_konflik_409(spec) -> None:
    op = spec["paths"]["/api/v1/visits"]["post"]
    media = op["responses"]["409"]["content"]["application/json"]
    kode = {contoh["value"]["code"] for contoh in media["examples"].values()}
    assert {"VISIT_DUPLICATE", "CLINIC_CLOSED", "QUOTA_EXCEEDED"} <= kode


async def test_cancel_mendokumentasikan_409_not_cancellable(spec) -> None:
    op = spec["paths"]["/api/v1/visits/{visit_id}/cancel"]["post"]
    contoh = op["responses"]["409"]["content"]["application/json"]["example"]
    assert contoh["code"] == "VISIT_NOT_CANCELLABLE"
    assert op["responses"]["200"]["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/VisitDetail"
    }


async def test_schema_kunci_punya_contoh_response(spec) -> None:
    schemas = spec["components"]["schemas"]
    for nama in (
        "ErrorResponse",
        "RegisterResponse",
        "LoginResponse",
        "PatientOut",
        "PatientListResponse",
        "ServiceOut",
        "VisitCreated",
        "VisitDetail",
    ):
        assert schemas[nama].get("examples"), f"{nama} tidak punya examples"