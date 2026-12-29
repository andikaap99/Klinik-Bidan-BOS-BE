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
    "/api/v1/visits/walk-in",
    "/api/v1/visits/{visit_id}",
    "/api/v1/visits/{visit_id}/cancel",
    "/api/v1/visits/{visit_id}/status",
    "/api/v1/queue",
    "/api/v1/visits/{visit_id}/medical_record",
    "/api/v1/medical_record",
    "/api/v1/estimation",
    "/api/v1/predict",
    "/api/v1/analytics/clustering",
    "/api/v1/patient-visit-distribution",
    "/api/v1/analytics/summary",
    "/api/v1/analytics/trend",
    "/api/v1/analytics/breakdown",
    "/api/v1/analytics/scheduled-patients",
    "/api/v1/analytics/medicines",
    "/api/v1/analytics/insight/prediksi",
    "/api/v1/analytics/insight/profil",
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
        "VisitEstimation",
        "VisitItem",
        "VisitListResponse",
        "QueueResponse",
        "MedicalRecordOutBidan",
        "MedicalRecordOutPasien",
        "HistoryResponse",
        "PrediksiResponse",
        "PrediksiHari",
        "PrediksiLayanan",
        "ClusteringResponse",
        "SegmenUsia",
        "SegmenTerbanyak",
        "LayananJumlah",
        "Periode",
        "PatientVisitDistribution",
        "MonthlyVisit",
        "DailyPoisson",
        "WeekdayAverage",
        "PoissonPoint",
        "ScheduledPatientsResponse",
        "ScheduledPatientItem",
        "PasienRingkas",
        "LayananRingkas",
        "MedicineUsageResponse",
        "MedicineUsageItem",
        "SummaryResponse",
        "TrendResponse",
        "TrendPoint",
        "BreakdownResponse",
        "BreakdownLayanan",
        "BreakdownSesi",
        "BreakdownHari",
        "InsightResponse",
        "InsightProfilResponse",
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


def _resolve(spec: dict, schema: dict) -> dict:
    """Resolusi `$ref` satu tingkat (cukup untuk komponen lokal)."""
    if "$ref" in schema:
        nama = schema["$ref"].split("/")[-1]
        return spec["components"]["schemas"][nama]
    return schema


# Kode error yang boleh muncul (kontrak §1 + kode implementasi)
KODE_ERROR_TERDAFTAR = {
    "BAD_REQUEST",
    "INVALID_CREDENTIALS",
    "TOKEN_EXPIRED",
    "FORBIDDEN",
    "NOT_FOUND",
    "METHOD_NOT_ALLOWED",
    "VALIDATION_ERROR",
    "USERNAME_TAKEN",
    "PATIENT_EXISTS",
    "VISIT_DUPLICATE",
    "VISIT_NOT_CANCELLABLE",
    "INVALID_STATUS_TRANSITION",
    "CLINIC_CLOSED",
    "RECORD_EXISTS",
    "VISIT_NOT_EXAMINABLE",
    "QUOTA_EXCEEDED",
    "DB_UNAVAILABLE",
    "INTERNAL_ERROR",
}

# Endpoint khusus pasien (bidan harus 403) — dijaga agar 403 terdokumentasi
ENDPOINT_KHUSUS_PASIEN = {
    "/api/v1/patients": ["get", "post"],
}


async def test_semua_operasi_punya_summary_dan_description(spec) -> None:
    """Swagger harus menjelaskan endpoint, bukan cuma 'Create Visit' otomatis."""
    kurang = []
    for path, ops in spec["paths"].items():
        for method, op in ops.items():
            if not op.get("summary"):
                kurang.append(f"{method.upper()} {path} tanpa summary")
            if not (op.get("description") or "").strip():
                kurang.append(f"{method.upper()} {path} tanpa description")
            if (op.get("summary") or "").lower().startswith(
                ("create ", "read ", "update ", "get ", "post ")
            ):
                kurang.append(f"{method.upper()} {path} summary masih bahasa Inggris otomatis")
    assert not kurang, kurang


async def test_tag_operasi_terdaftar_di_metadata(spec) -> None:
    """Tag tak terdaftar membuat pengelompokan Swagger tanpa penjelasan."""
    terdaftar = {tag["name"] for tag in spec.get("tags", [])}
    for path, ops in spec["paths"].items():
        for method, op in ops.items():
            for tag in op.get("tags", []):
                assert tag in terdaftar, f"{method.upper()} {path} memakai tag liar: {tag}"


async def test_semua_status_error_memakai_ErrorResponse(spec) -> None:
    """Semua 4xx/5xx harus envelope kontrak, bukan bentuk bawaan FastAPI."""
    menyimpang = []
    for path, ops in spec["paths"].items():
        for method, op in ops.items():
            for code, resp in op["responses"].items():
                if not (code.startswith("4") or code.startswith("5")):
                    continue
                schema = resp.get("content", {}).get("application/json", {}).get("schema")
                if not schema or schema.get("$ref") != "#/components/schemas/ErrorResponse":
                    menyimpang.append(f"{method.upper()} {path} {code} -> {schema}")
    assert not menyimpang, menyimpang


async def test_kode_error_dalam_contoh_terdaftar(spec) -> None:
    """Contoh error tidak boleh memakai kode karangan di luar daftar kontrak."""
    asing = []
    for path, ops in spec["paths"].items():
        for method, op in ops.items():
            for code, _resp in op["responses"].items():
                if not (code.startswith("4") or code.startswith("5")):
                    continue
                for contoh in _contoh(op, int(code)):
                    if contoh.get("code") not in KODE_ERROR_TERDAFTAR:
                        asing.append(f"{method.upper()} {path} {code} -> {contoh.get('code')}")
    assert not asing, asing


async def test_contoh_response_2xx_sesuai_schema(spec) -> None:
    """Contoh response tidak boleh kehilangan field wajib atau menambah field asing."""
    masalah = []
    for path, ops in spec["paths"].items():
        for method, op in ops.items():
            for code, resp in op["responses"].items():
                if not code.startswith("2"):
                    continue
                media = resp.get("content", {}).get("application/json", {})
                schema = _resolve(spec, media.get("schema", {}))
                if not schema.get("properties"):
                    continue
                wajib = set(schema.get("required", schema["properties"]))
                untuk_semua = [*(m.get("example") for m in [media] if m),
                               *[v["value"] for v in media.get("examples", {}).values()]]
                for contoh in filter(None, untuk_semua):
                    if not isinstance(contoh, dict):
                        continue
                    asing = set(contoh) - set(schema["properties"])
                    hilang = wajib - set(contoh)
                    if asing or hilang:
                        masalah.append(
                            f"{method.upper()} {path} {code}: asing={sorted(asing)} "
                            f"hilang={sorted(hilang)}"
                        )
    assert not masalah, masalah


async def test_contoh_schema_komponen_sesuai_properties(spec) -> None:
    """`examples` di schema komponen: field wajib lengkap, tanpa field asing.

    Field opsional boleh tidak muncul di contoh (mis. PATCH parsial). Field
    bertipe nullable (mis. `started_at`) juga boleh absen karena Pydantic
    membuang nilai `null` dari contoh schema.
    """

    def boleh_null(schema_prop: dict) -> bool:
        if schema_prop.get("type") == "null":
            return True
        return any(v.get("type") == "null" for v in schema_prop.get("anyOf", []))

    masalah = []
    for nama, schema in spec["components"]["schemas"].items():
        contoh = schema.get("examples")
        if not contoh:
            continue
        props = schema.get("properties", {})
        wajib = {
            f for f in schema.get("required", []) if not boleh_null(props.get(f, {}))
        }
        for item in contoh:
            if not isinstance(item, dict):
                continue
            asing = set(item) - set(props)
            hilang = wajib - set(item)
            if asing or hilang:
                masalah.append(f"{nama}: asing={sorted(asing)} hilang={sorted(hilang)}")
    assert not masalah, masalah


async def test_endpoint_khusus_pasien_mendokumentasikan_403(spec) -> None:
    """Bidan memakai endpoint pasien -> 403, jadi harus terdokumentasi."""
    for path, methods in ENDPOINT_KHUSUS_PASIEN.items():
        for method in methods:
            op = spec["paths"][path][method]
            assert "403" in op["responses"], f"{method.upper()} {path} tanpa 403"


async def test_datetime_di_spec_tetap_string(spec) -> None:
    """Serializer lokal (LocalDatetime) tidak boleh mengubah tipe jadi object."""
    props = spec["components"]["schemas"]["VisitDetail"]["properties"]
    assert props["registered_at"]["type"] == "string"
    assert props["started_at"]["anyOf"][0]["type"] == "string"
    assert props["finished_at"]["anyOf"][0]["type"] == "string"


async def test_security_sesuai_kontrak(spec) -> None:
    """Publik vs terproteksi harus cocok dengan kontrak."""
    publik = {"/api/v1/health", "/api/v1/register", "/api/v1/login"}
    for path, ops in spec["paths"].items():
        for method, op in ops.items():
            if path in publik:
                assert not op.get("security"), f"{method.upper()} {path} seharusnya publik"
            else:
                assert op.get("security") == [{"HTTPBearer": []}], (
                    f"{method.upper()} {path} harus memakai HTTPBearer"
                )


async def test_contoh_403_sama_dengan_pesan_nyata(client, bidan_token) -> None:
    """Contoh 403 di Swagger harus memakai pesan yang benar-benar dikirim."""
    # Endpoint khusus pasien (booking) dipanggil bidan -> "Role tidak diizinkan ..."
    res = await client.post(
        "/visits", json={}, headers={"Authorization": f"Bearer {bidan_token}"}
    )
    assert res.status_code == 403
    spec = (await client.get("/openapi.json")).json()
    contoh = _contoh(spec["paths"]["/api/v1/visits"]["post"], 403)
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


async def test_semua_request_body_punya_contoh(spec) -> None:
    """Swagger harus menampilkan contoh JSON, bukan hanya tipe field."""
    kurang = []
    for path, ops in spec["paths"].items():
        for method, op in ops.items():
            body = op.get("requestBody")
            if not body:
                continue
            media = body["content"]["application/json"]
            schema_name = media.get("schema", {}).get("$ref", "").split("/")[-1]
            punya = (
                "example" in media
                or "examples" in media
                or bool(spec["components"]["schemas"].get(schema_name, {}).get("examples"))
            )
            if not punya:
                kurang.append(f"{method.upper()} {path}")
    assert not kurang, f"request body tanpa contoh: {kurang}"


async def test_request_body_mengikuti_aturan_validasi(spec) -> None:
    """Contoh di Swagger harus lolos aturan schema (bukan contoh asal-asalan)."""
    from pydantic import TypeAdapter

    import app.schemas.auth as auth_schemas
    import app.schemas.patient as patient_schemas

    pasangan = {
        "RegisterRequest": auth_schemas.RegisterRequest,
        "LoginRequest": auth_schemas.LoginRequest,
        "MeUpdate": auth_schemas.MeUpdate,
        "PasswordChange": auth_schemas.PasswordChange,
        "PatientCreate": patient_schemas.PatientCreate,
        "PatientUpdate": patient_schemas.PatientUpdate,
    }
    for nama, model in pasangan.items():
        contoh = spec["components"]["schemas"][nama].get("examples")
        assert contoh, f"{nama} belum punya contoh request"
        adapter = TypeAdapter(model)
        for item in contoh:
            adapter.validate_python(item)  # raise bila contoh melanggar aturan


async def test_contoh_response_200_ada_untuk_health_dan_password(spec) -> None:
    health = spec["paths"]["/api/v1/health"]["get"]["responses"]["200"]
    assert health["content"]["application/json"]["example"] == {
        "status": "ok",
        "db": "ok",
    }

    pwd = spec["paths"]["/api/v1/me/password"]["post"]["responses"]["200"]
    assert pwd["content"]["application/json"]["example"] == {
        "message": "Password berhasil diubah"
    }


async def test_services_menjelaskan_dua_bentuk_response(spec) -> None:
    media = spec["paths"]["/api/v1/services"]["get"]["responses"]["200"]["content"][
        "application/json"
    ]
    contoh = media["examples"]
    assert set(contoh) == {"pasien", "bidan"}
    assert "avg_duration_minutes" not in contoh["pasien"]["value"]["items"][0]
    assert "avg_duration_minutes" in contoh["bidan"]["value"]["items"][0]
    deskripsi = spec["paths"]["/api/v1/services"]["get"]["description"] or ""
    assert "avg_duration_minutes" in deskripsi
