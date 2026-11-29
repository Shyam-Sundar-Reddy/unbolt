import httpx
import pytest

from unbolt.avro.registry import (
    RegisteredSchema,
    check_compatibility,
    cross_check_compatibility,
    fetch_latest_schema,
    fetch_schema_by_id,
    register_schema,
)
from unbolt.dsl import build_dsl
from unbolt.exceptions import SchemaRegistryError
from unbolt.parser import parse_copybook


def _client(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler), base_url="http://registry")


def _dsl_root(source: str):
    return build_dsl(parse_copybook(source), source_file="<test>").roots[0]


def test_register_schema_posts_to_subjects_versions_and_returns_the_id() -> None:
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["method"] = request.method
        seen["path"] = request.url.path
        seen["body"] = request.read()
        return httpx.Response(200, json={"id": 42})

    client = _client(handler)
    schema_id = register_schema(client, "my-subject", {"type": "record", "name": "X", "fields": []})
    assert schema_id == 42
    assert seen["method"] == "POST"
    assert seen["path"] == "/subjects/my-subject/versions"
    assert b'"schema"' in seen["body"]


def test_fetch_schema_by_id_gets_schemas_ids_and_parses_the_schema_text() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/schemas/ids/7"
        return httpx.Response(200, json={"schema": '{"type": "long"}'})

    schema = fetch_schema_by_id(_client(handler), 7)
    assert schema == {"type": "long"}


def test_fetch_latest_schema_gets_the_latest_version_path() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/subjects/my-subject/versions/latest"
        return httpx.Response(
            200,
            json={
                "subject": "my-subject",
                "id": 3,
                "version": 5,
                "schema": '{"type": "string"}',
            },
        )

    result = fetch_latest_schema(_client(handler), "my-subject")
    assert result == RegisteredSchema(
        subject="my-subject", version=5, schema_id=3, schema={"type": "string"}
    )


def test_check_compatibility_posts_to_compatibility_endpoint() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/compatibility/subjects/my-subject/versions/latest"
        return httpx.Response(200, json={"is_compatible": False})

    assert check_compatibility(_client(handler), "my-subject", {"type": "int"}) is False


def test_check_compatibility_against_a_specific_version() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/compatibility/subjects/my-subject/versions/3"
        return httpx.Response(200, json={"is_compatible": True})

    ok = check_compatibility(_client(handler), "my-subject", {"type": "int"}, version="3")
    assert ok is True


def test_a_non_2xx_response_raises_schema_registry_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, json={"error_code": 40401, "message": "Subject not found"})

    with pytest.raises(SchemaRegistryError, match="404"):
        fetch_latest_schema(_client(handler), "missing-subject")


def test_a_transport_failure_raises_schema_registry_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused")

    with pytest.raises(SchemaRegistryError, match="failed"):
        register_schema(_client(handler), "my-subject", {"type": "int"})


def test_a_non_object_json_body_raises_schema_registry_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=[1, 2, 3])

    with pytest.raises(SchemaRegistryError, match="non-object JSON body"):
        register_schema(_client(handler), "my-subject", {"type": "int"})


def test_cross_check_compatibility_reports_agreement() -> None:
    # Adding a field purely at the end is FORWARD (decision 0011) -
    # satisfies_mode("FORWARD", "forward") is True, and the registry
    # (mocked) also says compatible, so the two verdicts agree.
    old = _dsl_root("01 X.\n  05 A PIC 9(3).")
    new = _dsl_root("01 X.\n  05 A PIC 9(3).\n  05 B PIC 9(2).")

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"is_compatible": True})

    result = cross_check_compatibility(
        _client(handler), "my-subject", old, new, {"type": "int"}, "forward"
    )
    assert result.local.compatibility == "FORWARD"
    assert result.local_satisfies_mode is True
    assert result.registry_compatible is True
    assert result.agrees is True


def test_cross_check_compatibility_reports_disagreement_without_hiding_it() -> None:
    # Same FORWARD-safe change, but the registry (mocked) says
    # incompatible - the two verdicts genuinely disagree, and that
    # disagreement must be visible, not silently resolved either way.
    old = _dsl_root("01 X.\n  05 A PIC 9(3).")
    new = _dsl_root("01 X.\n  05 A PIC 9(3).\n  05 B PIC 9(2).")

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"is_compatible": False})

    result = cross_check_compatibility(
        _client(handler), "my-subject", old, new, {"type": "int"}, "forward"
    )
    assert result.local_satisfies_mode is True
    assert result.registry_compatible is False
    assert result.agrees is False
