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

def _contoh(op: dict, code: int) -> list[dict]:
    """Ambil semua contoh response (example tunggal atau examples bernama)."""
    media = op["responses"][str(code)]["content"]["application/json"]
    if "examples" in media:
        return [v["value"] for v in media["examples"].values()]
    if "example" in media:
        return [media["example"]]
    return []


async def test_contoh_403_sama_dengan_pesan_nyata(client, bidan_token) -> None:
    """Contoh 403 di Swagger harus memakai pesan yang benar-benar dikirim."""
    # Endpoint khusus pasien dipanggil bidan -> "Role tidak diizinkan ..."
    res = await client.get("/patients", headers={"Authorization": f"Bearer {bidan_token}"})
    assert res.status_code == 403
    spec = (await client.get("/openapi.json")).json()
    contoh = _contoh(spec["paths"]["/api/v1/patients"]["get"], 403)
    assert {"code": res.json()["code"], "message": res.json()["message"]} in contoh

    # Password lama salah -> FORBIDDEN dengan pesan berbeda
    spec_pwd = _contoh(spec["paths"]["/api/v1/me/password"]["post"], 403)
    assert any(c["message"] == "Password lama tidak sesuai" for c in spec_pwd)


async def test_contoh_404_sama_dengan_pesan_nyata(client, pasien_account) -> None:
    import uuid as uuid_mod

    res = await client.get(
        f"/patients/{uuid_mod.uuid4()}", headers=pasien_account["headers"]
    )
    assert res.status_code == 404
    spec = (await client.get("/openapi.json")).json()
    contoh = _contoh(spec["paths"]["/api/v1/patients/{patient_id}"]["get"], 404)
    assert {"code": res.json()["code"], "message": res.json()["message"]} in contoh

    res_v = await client.post(
        f"/visits/{uuid_mod.uuid4()}/cancel", headers=pasien_account["headers"]
    )
    assert res_v.status_code == 404
    contoh_v = _contoh(spec["paths"]["/api/v1/visits/{visit_id}/cancel"]["post"], 404)
    assert {"code": res_v.json()["code"], "message": res_v.json()["message"]} in contoh_v


async def test_contoh_401_terdokumentasi(client) -> None:
    """Tanpa header Authorization: pesannya ada di daftar contoh 401."""
    res = await client.get("/me")
    assert res.status_code == 401
    spec = (await client.get("/openapi.json")).json()
    contoh = _contoh(spec["paths"]["/api/v1/me"]["get"], 401)
    assert {"code": res.json()["code"], "message": res.json()["message"]} in contoh
    # Varian kedaluwarsa tetap terdokumentasi
    assert any(c["code"] == "TOKEN_EXPIRED" for c in contoh)
