"""Confluent Schema Registry REST client (phase.md Phase 11, third
slice). A minimal, deliberately narrow client - register/fetch a
schema by subject or ID, and check compatibility against the
registry's own API - not a general-purpose Schema Registry SDK.

Deliberately `httpx`, not `confluent-kafka` (which would pull in
`librdkafka`, a heavyweight native dependency, for what's only ever a
REST need here) - already pre-justified in phase.md for exactly this
reason, and lives behind the same `[avro]` extra `avro.wire` already
uses.

Every function here takes an already-constructed `httpx.Client` as
its first argument (dependency injection) rather than building or
owning one itself - this keeps the module trivially testable (a
client built with `transport=httpx.MockTransport(...)` behaves
identically to a real one to every function here, so tests never need
a real registry or network access) and leaves the registry's base
URL, auth, timeout, and retry policy entirely to the caller, which
already knows its own registry's address and credentials; this module
has no opinion on any of that.

Every REST call that returns a non-2xx response, or whose transport
itself fails (connection refused, DNS failure, timeout), raises
SchemaRegistryError - wrapping the underlying httpx exception rather
than letting it leak past this module's own interface, the same
"every unbolt error is rooted at UnboltError" discipline every other
core module already follows.

`cross_check_compatibility()` is the one function that ties this
module to Phase 9: it runs `classify_compatibility()`/`satisfies_mode()`
(decision 0011's positional, not Avro-tagged, compatibility rules)
against the same two DSL shapes the registry is being asked about,
and reports whether unbolt's own structural verdict agrees with the
registry's own answer - never silently preferring one over the other,
and never treating a disagreement as unbolt being wrong (the registry
judges the *Avro* schema's own tagged-field compatibility rules, which
are a different, real comparison from unbolt's positional one - see
decision 0011's own context section).
"""

import json
from dataclasses import dataclass
from typing import Any

import httpx

from unbolt.dsl.schema import FieldNode
from unbolt.exceptions import SchemaRegistryError
from unbolt.variants.compat import classify_compatibility, satisfies_mode
from unbolt.variants.model import CompatibilityResult


@dataclass(frozen=True, slots=True)
class RegisteredSchema:
    """One subject/version/ID/schema tuple, as the registry itself returns it."""

    subject: str
    version: int
    schema_id: int
    schema: dict[str, object]


@dataclass(frozen=True, slots=True)
class CompatibilityCrossCheck:
    """unbolt's own structural verdict next to the registry's own answer."""

    local: CompatibilityResult
    local_satisfies_mode: bool
    registry_compatible: bool
    agrees: bool


def _request(
    client: httpx.Client, method: str, path: str, *, json_body: dict[str, object] | None = None
) -> dict[str, Any]:
    # The registry's response body is untyped JSON - Any is the
    # correct boundary type here (the same reason json.loads() itself
    # returns Any), not a type-checking shortcut. Every field this
    # module actually reads back out is narrowed explicitly below
    # (str(...)/int(...)/json.loads(...)), so a malformed response
    # still fails loudly, just via that narrowing instead of here.
    try:
        response = client.request(method, path, json=json_body)
        response.raise_for_status()
    except httpx.HTTPStatusError as exc:
        raise SchemaRegistryError(
            f"{method} {path} returned {exc.response.status_code}: {exc.response.text}"
        ) from exc
    except httpx.HTTPError as exc:
        raise SchemaRegistryError(f"{method} {path} failed: {exc}") from exc
    body = response.json()
    if not isinstance(body, dict):
        raise SchemaRegistryError(f"{method} {path} returned a non-object JSON body: {body!r}")
    return body


def register_schema(client: httpx.Client, subject: str, schema: dict[str, object]) -> int:
    """Registers (pushes) a schema under a subject, returning its ID.

    Args: client (httpx.Client): already configured (base URL, auth,
            timeout) by the caller.
        subject (str): the registry subject name.
        schema (dict[str, object]): an Avro schema, e.g. as
            generate_avro_schema() returns after json.loads.
    Returns: int: the schema's registry-assigned ID (the same ID
        encode_confluent() needs for this schema).
    Raises:
        SchemaRegistryError: a non-2xx response, or the request itself
            failed.
    Example:
        >>> import httpx
        >>> def handler(request: httpx.Request) -> httpx.Response:
        ...     return httpx.Response(200, json={"id": 1})
        >>> client = httpx.Client(
        ...     transport=httpx.MockTransport(handler), base_url="http://registry"
        ... )
        >>> register_schema(client, "my-subject", {"type": "int"})
        1
    """
    body = _request(
        client, "POST", f"/subjects/{subject}/versions", json_body={"schema": json.dumps(schema)}
    )
    return int(body["id"])


def fetch_schema_by_id(client: httpx.Client, schema_id: int) -> dict[str, object]:
    """Fetches (pulls) a schema by its registry-assigned ID.

    Args: client (httpx.Client): already configured by the caller.
        schema_id (int): the ID, e.g. decode_confluent()'s own first
            return value.
    Returns: dict[str, object]: the parsed Avro schema.
    Raises:
        SchemaRegistryError: a non-2xx response (e.g. unknown ID), or
            the request itself failed.
    Example:
        >>> import httpx
        >>> def handler(request: httpx.Request) -> httpx.Response:
        ...     return httpx.Response(200, json={"schema": '{"type": "int"}'})
        >>> client = httpx.Client(
        ...     transport=httpx.MockTransport(handler), base_url="http://registry"
        ... )
        >>> fetch_schema_by_id(client, 1)
        {'type': 'int'}
    """
    body = _request(client, "GET", f"/schemas/ids/{schema_id}")
    parsed = json.loads(body["schema"])
    if not isinstance(parsed, dict):
        raise SchemaRegistryError(f"schema ID {schema_id}'s own schema text isn't a JSON object")
    return parsed


def fetch_latest_schema(client: httpx.Client, subject: str) -> RegisteredSchema:
    """Fetches (pulls) a subject's latest registered schema.

    Args: client (httpx.Client): already configured by the caller.
        subject (str): the registry subject name.
    Returns: RegisteredSchema: the subject's latest version, ID, and schema.
    Raises:
        SchemaRegistryError: a non-2xx response (e.g. unknown subject),
            or the request itself failed.
    Example:
        >>> import httpx
        >>> def handler(request: httpx.Request) -> httpx.Response:
        ...     return httpx.Response(200, json={
        ...         "subject": "my-subject", "id": 1, "version": 3,
        ...         "schema": '{"type": "int"}',
        ...     })
        >>> client = httpx.Client(
        ...     transport=httpx.MockTransport(handler), base_url="http://registry"
        ... )
        >>> fetch_latest_schema(client, "my-subject")
        RegisteredSchema(subject='my-subject', version=3, schema_id=1, schema={'type': 'int'})
    """
    body = _request(client, "GET", f"/subjects/{subject}/versions/latest")
    schema = json.loads(body["schema"])
    if not isinstance(schema, dict):
        raise SchemaRegistryError(f"{subject!r}'s latest schema text isn't a JSON object")
    return RegisteredSchema(
        subject=str(body["subject"]),
        version=int(body["version"]),
        schema_id=int(body["id"]),
        schema=schema,
    )


def check_compatibility(
    client: httpx.Client, subject: str, schema: dict[str, object], *, version: str = "latest"
) -> bool:
    """Asks the registry whether `schema` is compatible with one of a subject's versions.

    Args: client (httpx.Client): already configured by the caller.
        subject (str): the registry subject name.
        schema (dict[str, object]): the candidate (usually new) schema.
        version (str): which registered version to compare against -
            "latest" (default) or a specific version number as a string.
    Returns: bool: the registry's own `is_compatible` verdict, under
        whatever compatibility level the subject is itself configured
        with on the registry - this function has no say over that
        configuration.
    Raises:
        SchemaRegistryError: a non-2xx response (e.g. unknown subject/
            version), or the request itself failed.
    Example:
        >>> import httpx
        >>> def handler(request: httpx.Request) -> httpx.Response:
        ...     return httpx.Response(200, json={"is_compatible": True})
        >>> client = httpx.Client(
        ...     transport=httpx.MockTransport(handler), base_url="http://registry"
        ... )
        >>> check_compatibility(client, "my-subject", {"type": "int"})
        True
    """
    body = _request(
        client,
        "POST",
        f"/compatibility/subjects/{subject}/versions/{version}",
        json_body={"schema": json.dumps(schema)},
    )
    return bool(body["is_compatible"])


def cross_check_compatibility(
    client: httpx.Client,
    subject: str,
    old_root: FieldNode,
    new_root: FieldNode,
    new_schema: dict[str, object],
    mode: str,
) -> CompatibilityCrossCheck:
    """Compares unbolt's own structural verdict against the registry's.

    Args: client (httpx.Client): already configured by the caller.
        subject (str): the registry subject `new_schema` is checked
            against (its latest registered version).
        old_root (FieldNode): the DSL root classify_compatibility()
            treats as the prior version.
        new_root (FieldNode): the DSL root classify_compatibility()
            treats as the candidate version.
        new_schema (dict[str, object]): `new_root`'s own Avro schema
            (e.g. from generate_avro_schema()), sent to the registry's
            compatibility endpoint.
        mode (str): "backward", "forward", or "full" - passed straight
            to satisfies_mode().
    Returns: CompatibilityCrossCheck: both verdicts side by side, plus
        whether they agree - never collapsed into one boolean, since a
        disagreement is itself a fact worth seeing (decision 0011's
        positional rules and the registry's own tagged-field rules are
        two different, real comparisons, not the same question asked
        twice).
    Raises:
        UnknownCompatibilityModeError: `mode` isn't one of the three
            above (propagated from satisfies_mode()).
        SchemaRegistryError: the registry call failed.
    Example:
        >>> import httpx
        >>> from unbolt.dsl import build_dsl
        >>> from unbolt.parser import parse_copybook
        >>> old = build_dsl(
        ...     parse_copybook("01 X.\\n  05 A PIC 9(3)."), source_file="<t>"
        ... ).roots[0]
        >>> new = build_dsl(
        ...     parse_copybook("01 X.\\n  05 A PIC 9(3).\\n  05 B PIC 9(2)."),
        ...     source_file="<t>",
        ... ).roots[0]
        >>> def handler(request: httpx.Request) -> httpx.Response:
        ...     return httpx.Response(200, json={"is_compatible": True})
        >>> client = httpx.Client(
        ...     transport=httpx.MockTransport(handler), base_url="http://registry"
        ... )
        >>> result = cross_check_compatibility(
        ...     client, "my-subject", old, new, {"type": "int"}, "forward"
        ... )
        >>> result.local.compatibility
        'FORWARD'
        >>> result.agrees
        True
    """
    local = classify_compatibility(old_root, new_root)
    local_satisfies_mode = satisfies_mode(local.compatibility, mode)
    registry_compatible = check_compatibility(client, subject, new_schema)
    return CompatibilityCrossCheck(
        local=local,
        local_satisfies_mode=local_satisfies_mode,
        registry_compatible=registry_compatible,
        agrees=local_satisfies_mode == registry_compatible,
    )
