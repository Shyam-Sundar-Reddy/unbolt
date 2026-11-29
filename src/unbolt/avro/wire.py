"""Confluent wire-format Avro encode/decode (phase.md Phase 11, second
slice). No Schema Registry client yet (a later slice) - this module
takes the schema and schema ID as explicit parameters, since there is
nothing yet that could resolve an ID to a schema on its own.

Confluent's wire format (used by Kafka's Avro serializers, and the
format a Schema Registry client will eventually need to read/write):
one magic byte (always `0x00`), a 4-byte big-endian schema ID, then
the Avro binary encoding of the value with no schema embedded in the
payload itself - the ID is the only pointer to which schema decodes
it.

`fastavro`'s `schemaless_writer`/`schemaless_reader` do the actual
binary Avro encoding (zig-zag varints for int/long, length-prefixed
bytes/strings, recursive record/array encoding, with no schema written
into the stream - exactly the "no embedded schema" half of the
Confluent envelope). Hand-rolling that encoding is exactly the kind of
"silent lossy guess" risk CLAUDE.md's hard rules warn against; this is
the first Phase 11 slice that actually needs `fastavro` (the prior
slice, schema emission, didn't), so it's the first point this
dependency is real rather than merely planned - it lives behind the
`[avro]` extra (mirroring `[mcp]`'s own `fastmcp`), never the base
install, and - like `mcp_server.py`'s own plain `from fastmcp import
FastMCP` - this module imports it unguarded at module level: nothing
in core imports `avro.wire`, so a caller who hasn't installed `[avro]`
simply never triggers this import unless they explicitly reach for it.

The same round-trip guarantee goal.md §7 states for every target
applies here at the Avro-value level: `decode_confluent(encode_confluent(
schema, value, id), schema) == (id, value)` for any value matching the
schema - this module never reinterprets or best-effort-decodes a
malformed envelope.
"""

import io
import struct

import fastavro

from unbolt.exceptions import InvalidConfluentEnvelopeError

_MAGIC_BYTE = 0
_HEADER_FORMAT = ">BI"  # 1-byte magic + 4-byte big-endian schema ID
_HEADER_SIZE = struct.calcsize(_HEADER_FORMAT)


def encode_confluent(schema: dict[str, object], value: dict[str, object], schema_id: int) -> bytes:
    """Encodes one Avro value as a Confluent wire-format message.

    Args: schema (dict[str, object]): a parsed or unparsed Avro schema
            (as generate_avro_schema() returns, after json.loads, or
            any equivalent Avro schema dict).
        value (dict[str, object]): a value already shaped to match `schema` (field
            names, nesting, and array/record shape all as the schema
            declares) - this function does no COBOL-to-Avro value
            conversion of its own.
        schema_id (int): the schema's registry ID, written into the
            envelope as a 4-byte big-endian unsigned integer.
    Returns: bytes: `0x00` + schema_id (4 bytes, big-endian) + the
        Avro binary encoding of `value` under `schema`, no embedded
        schema.
    Example:
        >>> schema = {"type": "record", "name": "X", "fields": [
        ...     {"name": "A", "type": "int"}]}
        >>> msg = encode_confluent(schema, {"A": 7}, schema_id=3)
        >>> msg[:5]
        b'\\x00\\x00\\x00\\x00\\x03'
    """
    parsed = fastavro.parse_schema(schema)
    buf = io.BytesIO()
    buf.write(struct.pack(_HEADER_FORMAT, _MAGIC_BYTE, schema_id))
    fastavro.schemaless_writer(buf, parsed, value)
    return buf.getvalue()


def decode_confluent(data: bytes, schema: dict[str, object]) -> tuple[int, dict[str, object]]:
    """Decodes a Confluent wire-format message under a known schema.

    Args: data (bytes): a full Confluent-framed message (magic byte +
            4-byte schema ID + Avro binary payload).
        schema (dict[str, object]): the Avro schema `data`'s own schema
            ID refers to - the caller's responsibility to supply the
            right one; this function never guesses from the bytes
            alone (there's nothing in the envelope to guess from, by
            design).
    Returns: tuple[int, dict[str, object]]: the schema ID read from the
        envelope, and the decoded value.
    Raises:
        InvalidConfluentEnvelopeError: `data` is shorter than the
            5-byte header, or its first byte isn't the `0x00` magic
            byte - never decoded on a best-effort basis.
    Example:
        >>> schema = {"type": "record", "name": "X", "fields": [
        ...     {"name": "A", "type": "int"}]}
        >>> msg = encode_confluent(schema, {"A": 7}, schema_id=3)
        >>> decode_confluent(msg, schema)
        (3, {'A': 7})
    """
    if len(data) < _HEADER_SIZE:
        raise InvalidConfluentEnvelopeError(
            f"Confluent envelope needs {_HEADER_SIZE} header bytes, got {len(data)}"
        )
    magic, schema_id = struct.unpack(_HEADER_FORMAT, data[:_HEADER_SIZE])
    if magic != _MAGIC_BYTE:
        raise InvalidConfluentEnvelopeError(
            f"Confluent envelope's magic byte is {magic:#04x}, expected {_MAGIC_BYTE:#04x}"
        )
    parsed = fastavro.parse_schema(schema)
    payload = io.BytesIO(data[_HEADER_SIZE:])
    value = fastavro.schemaless_reader(payload, parsed)
    if not isinstance(value, dict):
        raise InvalidConfluentEnvelopeError(
            f"decoded Avro value is a {type(value).__name__}, not a record - "
            "only a record schema's top-level value is supported"
        )
    return schema_id, value
