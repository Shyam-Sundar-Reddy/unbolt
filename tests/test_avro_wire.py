import json
from decimal import Decimal
from pathlib import Path

import pytest

from unbolt.avro.schema import generate_avro_schema
from unbolt.avro.wire import decode_confluent, encode_confluent
from unbolt.dsl import build_dsl
from unbolt.exceptions import InvalidConfluentEnvelopeError
from unbolt.generators.resolve import resolve_mapping
from unbolt.mapping import recommend_mappings
from unbolt.overrides import Overrides
from unbolt.parser import parse_copybook

FIXTURES_DIR = Path(__file__).parent.parent / "fixtures"

_FLAT_SCHEMA = {
    "type": "record",
    "name": "Rec",
    "fields": [
        {"name": "A", "type": "int"},
        {"name": "B", "type": "string"},
    ],
}


def test_round_trip_preserves_schema_id_and_value() -> None:
    value = {"A": 42, "B": "hello"}
    msg = encode_confluent(_FLAT_SCHEMA, value, schema_id=7)
    schema_id, decoded = decode_confluent(msg, _FLAT_SCHEMA)
    assert schema_id == 7
    assert decoded == value


def test_magic_byte_is_always_zero_and_schema_id_is_big_endian() -> None:
    msg = encode_confluent(_FLAT_SCHEMA, {"A": 1, "B": "x"}, schema_id=0x01020304)
    assert msg[0] == 0x00
    assert msg[1:5] == b"\x01\x02\x03\x04"


def test_payload_has_no_embedded_schema() -> None:
    # The Avro payload itself never contains field names/types - only
    # the 5-byte header plus the raw encoded value. A long "B" string
    # would appear in the bytes if (and only if) the schema were
    # embedded; the field name "B" itself never would be either way,
    # but checking the message is far shorter than the schema's own
    # JSON text is a cheap, real signal that nothing schema-shaped got
    # written into the payload.
    msg = encode_confluent(_FLAT_SCHEMA, {"A": 1, "B": "x"}, schema_id=1)
    assert len(msg) < len(json.dumps(_FLAT_SCHEMA))


def test_decode_rejects_data_shorter_than_the_header() -> None:
    with pytest.raises(InvalidConfluentEnvelopeError, match="needs 5 header bytes"):
        decode_confluent(b"\x00\x00\x00", _FLAT_SCHEMA)


def test_decode_rejects_a_non_zero_magic_byte() -> None:
    bad = bytes([0x01, 0x00, 0x00, 0x00, 0x01]) + b"\x02\x02x"
    with pytest.raises(InvalidConfluentEnvelopeError, match="magic byte"):
        decode_confluent(bad, _FLAT_SCHEMA)


def test_decode_rejects_a_non_record_top_level_schema() -> None:
    msg = encode_confluent({"type": "int"}, 5, schema_id=1)  # type: ignore[arg-type]
    with pytest.raises(InvalidConfluentEnvelopeError, match="not a record"):
        decode_confluent(msg, {"type": "int"})


def test_round_trips_a_real_generated_schema_with_nested_groups_and_occurs() -> None:
    source = (FIXTURES_DIR / "occurs_table.cpy").read_text()
    dsl = build_dsl(parse_copybook(source), source_file="occurs_table.cpy")
    resolved = resolve_mapping(recommend_mappings(dsl, "avro"), Overrides())
    schema = json.loads(generate_avro_schema(dsl, resolved)["InventoryRecord"])

    value = {
        "WarehouseId": 1234,
        "ItemCount": 2,
        "ItemTable": [
            {"ItemSku": "WIDGET-001", "ItemQty": 10},
            {"ItemSku": "GADGET-002", "ItemQty": 5},
        ],
    }
    msg = encode_confluent(schema, value, schema_id=99)
    schema_id, decoded = decode_confluent(msg, schema)
    assert schema_id == 99
    assert decoded == value


def test_round_trips_a_decimal_field() -> None:
    source = (FIXTURES_DIR / "flat_display.cpy").read_text()
    dsl = build_dsl(parse_copybook(source), source_file="flat_display.cpy")
    resolved = resolve_mapping(recommend_mappings(dsl, "avro"), Overrides())
    schema = json.loads(generate_avro_schema(dsl, resolved)["CustomerRecord"])

    value = {
        "CustomerId": 123456,
        "CustomerAge": -45,
        "AccountBalance": Decimal("1234.56"),
    }
    msg = encode_confluent(schema, value, schema_id=1)
    _, decoded = decode_confluent(msg, schema)
    assert decoded == value
