import json
from pathlib import Path

import pytest

from unbolt.avro.schema import generate_avro_schema
from unbolt.dsl import build_dsl
from unbolt.exceptions import UnapprovedMappingError, UnsupportedDecodeError
from unbolt.generators.resolve import resolve_mapping
from unbolt.mapping import recommend_mappings
from unbolt.overrides import Overrides, apply_override
from unbolt.parser import parse_copybook

FIXTURES_DIR = Path(__file__).parent.parent / "fixtures"


def _generate(source: str, overrides: Overrides | None = None) -> dict[str, str]:
    dsl = build_dsl(parse_copybook(source), source_file="<test>")
    overrides = overrides if overrides is not None else Overrides()
    resolved = resolve_mapping(recommend_mappings(dsl, "avro"), overrides)
    return generate_avro_schema(dsl, resolved)


def _schema(source: str, root_name: str, overrides: Overrides | None = None) -> dict:
    return json.loads(_generate(source, overrides)[root_name])


def _field(schema: dict, name: str) -> dict:
    for field in schema["fields"]:
        if field["name"] == name:
            return field
    raise AssertionError(f"no field named {name!r} in {schema['fields']!r}")


def test_flat_record_emits_int_and_decimal_fields() -> None:
    source = (FIXTURES_DIR / "flat_display.cpy").read_text()
    schema = _schema(source, "CustomerRecord")
    assert schema["type"] == "record"
    assert _field(schema, "CustomerId")["type"] == "int"
    assert _field(schema, "CustomerAge")["type"] == "int"
    balance = _field(schema, "AccountBalance")["type"]
    assert balance == {
        "type": "bytes",
        "logicalType": "decimal",
        "precision": 9,
        "scale": 2,
    }


def test_every_field_has_a_traceability_doc() -> None:
    source = (FIXTURES_DIR / "flat_display.cpy").read_text()
    schema = _schema(source, "CustomerRecord")
    doc = _field(schema, "CustomerAge")["doc"]
    assert "PIC S9(3)" in doc
    assert "offset=6" in doc
    assert "byte_size=3" in doc


def test_alphanumeric_field_becomes_a_plain_string() -> None:
    schema = _schema("01 REC.\n  05 NAME PIC X(10).", "Rec")
    assert _field(schema, "Name")["type"] == "string"


def test_edited_and_national_fields_also_become_strings() -> None:
    schema = _schema("01 REC.\n  05 AMT PIC ZZZ9.99.", "Rec")
    assert _field(schema, "Amt")["type"] == "string"


def test_nested_group_becomes_a_namespaced_record() -> None:
    source = (FIXTURES_DIR / "nested_groups.cpy").read_text()
    schema = _schema(source, "OrderRecord")
    header = _field(schema, "OrderHeader")["type"]
    assert header["type"] == "record"
    assert header["name"] == "OrderHeader"
    assert header["namespace"] == "OrderRecord"

    date_field = _field(header, "OrderDate")["type"]
    assert date_field["type"] == "record"
    assert date_field["namespace"] == "OrderRecord.OrderHeader"
    assert _field(date_field, "OrderYear")["type"] == "int"


def test_occurs_leaf_becomes_an_array() -> None:
    schema = _schema("01 REC.\n  05 SCORES PIC 9(2) OCCURS 3 TIMES.", "Rec")
    field = _field(schema, "Scores")["type"]
    assert field == {"type": "array", "items": "int"}


def test_occurs_group_becomes_an_array_of_records() -> None:
    source = (FIXTURES_DIR / "occurs_table.cpy").read_text()
    schema = _schema(source, "InventoryRecord")
    table = _field(schema, "ItemTable")["type"]
    assert table["type"] == "array"
    item = table["items"]
    assert item["type"] == "record"
    assert item["namespace"] == "InventoryRecord"
    assert _field(item, "ItemSku")["type"] == "string"
    assert _field(item, "ItemQty")["type"] == "int"


def test_redefines_field_is_an_ordinary_field_with_a_doc_note() -> None:
    source = (FIXTURES_DIR / "redefines_overlay.cpy").read_text()
    schema = _schema(source, "PaymentRecord")
    card = _field(schema, "CardData")
    check = _field(schema, "CheckData")
    assert "REDEFINES" not in card["doc"]
    assert "REDEFINES CARD-DATA" in check["doc"]
    # Both are ordinary fields in the same fields array - no union,
    # no dispatch, decision 0005's "two separate fields" exactly.
    assert check["type"]["type"] == "record"
    assert card["type"]["type"] == "record"


def test_comp1_and_comp2_need_a_forced_override() -> None:
    source = (FIXTURES_DIR / "mixed_usage.cpy").read_text()
    with pytest.raises(UnapprovedMappingError):
        _generate(source)


def test_comp1_and_comp2_with_forced_override_pass_through_unvalidated() -> None:
    source = (FIXTURES_DIR / "mixed_usage.cpy").read_text()
    overrides = apply_override(
        Overrides(),
        "FINANCIAL-RECORD.SENSOR-READING",
        "float",
        "best-effort IEEE754 approximation (goal.md section 5.4)",
        valid_choices=[],
        force=True,
    )
    overrides = apply_override(
        overrides,
        "FINANCIAL-RECORD.PRECISE-READING",
        "double",
        "best-effort IEEE754 approximation (goal.md section 5.4)",
        valid_choices=[],
        force=True,
    )
    schema = _schema(source, "FinancialRecord", overrides)
    assert _field(schema, "SensorReading")["type"] == "float"
    assert _field(schema, "PreciseReading")["type"] == "double"


def test_oversized_plain_integer_becomes_decimal_with_scale_zero() -> None:
    # mixed_usage.cpy's HUGE-VALUE: PIC S9(20), no scale - too big for
    # Avro's native long, so it falls back to the same decimal logical
    # type a real decimal field uses, just with scale=0 (decision 0013
    # extended to the plain-integer-overflow case, not a new policy).
    source = (FIXTURES_DIR / "mixed_usage.cpy").read_text()
    overrides = apply_override(
        Overrides(),
        "FINANCIAL-RECORD.SENSOR-READING",
        "float",
        "best-effort IEEE754 approximation (goal.md section 5.4)",
        valid_choices=[],
        force=True,
    )
    overrides = apply_override(
        overrides,
        "FINANCIAL-RECORD.PRECISE-READING",
        "double",
        "best-effort IEEE754 approximation (goal.md section 5.4)",
        valid_choices=[],
        force=True,
    )
    schema = _schema(source, "FinancialRecord", overrides)
    huge = _field(schema, "HugeValue")["type"]
    assert huge == {"type": "bytes", "logicalType": "decimal", "precision": 20, "scale": 0}


def test_scalar_root_is_unsupported() -> None:
    with pytest.raises(UnsupportedDecodeError, match="must be a group"):
        _generate("01 X PIC 9(3).")


def test_generating_twice_is_byte_identical() -> None:
    source = (FIXTURES_DIR / "nested_groups.cpy").read_text()
    assert _generate(source) == _generate(source)


def test_output_is_deterministically_sorted_json_with_trailing_newline() -> None:
    out = _generate("01 REC.\n  05 A PIC 9(1).")["Rec"]
    assert out.endswith("\n")
    # sort_keys=True: "fields" sorts before "name" sorts before "type".
    assert out.index('"fields"') < out.index('"name"') < out.index('"type"')
