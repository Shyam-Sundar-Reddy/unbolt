"""Avro `.avsc` schema emission from the DSL (phase.md Phase 11, decision
0013). Schema *shape* only - no Confluent wire-format binary encode/decode,
no Schema Registry client, both later Phase 11 slices.

Mirrors `generate_go()`/`generate_java()`'s own "types" step, not the
flyweight decoders: a schema has no runtime behavior to get wrong, so,
unlike the decoders (which needed 8 slices each to grow one hard
construct at a time), this covers every construct DSL v2 supports in
one slice, the same way `generate_go`/`generate_java` were each a
single, un-sliced function. `REDEFINES` is an ordinary field plus a
`"doc"` note (decision 0005's own "two separate fields, not a real
overlay" choice, ported unchanged - a schema has nothing to dispatch
at decode time, so there's nothing a sealed-interface-style overlay
would buy here that decision 0005 didn't already settle). `OCCURS`
becomes `{"type": "array", "items": <item type>}`, for a leaf or a
group alike, wrapped around whatever that item's own type already is.

Avro requires every named (`record`) type within one schema document
to be globally unique by `namespace`+`name` - nesting a record inside
another's `fields` does *not* scope its name away from a same-named
record elsewhere in the same document, unlike a Java inner class.
Every nested record is namespaced by its own ancestor path of Avro
names, *not including its own name* (e.g. a group directly under root
`Rec` gets namespace `"Rec"`, so full name `"Rec.CardData"`; a group
nested inside that one gets namespace `"Rec.CardData"`, full name
`"Rec.CardData.Something"`), the standard Avro idiom - this makes
every full name unique by construction (COBOL sibling names are
already unique within one parent), so no separate collision-detection
step is needed. The root record itself gets no namespace (it has no
ancestors).

Every decimal (`scale > 0`) field, and every plain integer field too
big for Avro's native `long`, resolves to the *same* fixed candidate
label `"decimal"` (see `mapping/avro_rules.py`) - both converge on
exactly one code path here: `{"type": "bytes", "logicalType":
"decimal", "precision": digits, "scale": scale}`, with `scale` simply
`0` for an oversized plain integer (a valid, exact Avro representation
of an arbitrary-precision integer). `precision`/`scale` are read
directly from `FieldNode.digits`/`.scale`, never parsed back out of
the resolved type name - the same discipline `java_decoder.py` already
uses for `BigDecimal`'s own `scale` parameter.

COMP-1/COMP-2 fields have no safe default (goal.md §5.4): `resolved`
only has an entry for one via an explicit forced override (e.g.
`"float"`/`"double"`, Avro's own native names, reusing Java's own
override vocabulary directly) - taken as-is, with no range check,
exactly as `generate_go()`/`generate_java()` already do for this case.

Every field gets a `"doc"` string naming its COBOL PIC (if any),
non-DISPLAY usage (if any), byte offset, byte size, and - if it
overlays another field - which one, for the field-to-rule
traceability goal.md's mission statement names explicitly. No field
is ever wrapped in a nullable union: a COBOL fixed-width record has no
concept of an absent field.
"""

import json

from unbolt.datatypes.sizing import is_alpha_pic, is_edited_pic, is_national_pic
from unbolt.dsl.schema import Dsl, FieldNode
from unbolt.exceptions import UnsupportedDecodeError
from unbolt.generators.naming import go_field_name

_DECIMAL_CANDIDATE = "decimal"


def generate_avro_schema(dsl: Dsl, resolved: dict[str, str]) -> dict[str, str]:
    """Emits one Avro record schema (`.avsc` JSON text) per DSL root.

    Args: dsl (Dsl): a parsed, built DSL tree.
        resolved (dict[str, str]): field_path -> chosen Avro type name,
            from generators.resolve_mapping() against a
            mapping.recommend_mappings(dsl, "avro") report - the same
            shape generate_go()/generate_java() take.
    Returns: dict[str, str]: {RecordName: avsc_json_text}, one
        self-contained JSON document per DSL root (Avro allows only
        one top-level named type per schema document anyway), each
        deterministically formatted (sorted keys, trailing newline),
        the same discipline Dsl.to_json() already uses.
    Raises:
        UnsupportedDecodeError: a root is a scalar (non-group) item.
        KeyError: `resolved` has no entry for a numeric field (every
            such field must come from a report produced with
            `recommend_mappings(dsl, "avro")`).
    Example:
        >>> from unbolt.dsl import build_dsl
        >>> from unbolt.mapping import recommend_mappings
        >>> from unbolt.generators import resolve_mapping
        >>> from unbolt.overrides import Overrides
        >>> from unbolt.parser import parse_copybook
        >>> dsl = build_dsl(parse_copybook("01 X.\\n  05 A PIC 9(3)."), source_file="<t>")
        >>> resolved = resolve_mapping(recommend_mappings(dsl, "avro"), Overrides())
        >>> '"type": "int"' in generate_avro_schema(dsl, resolved)["X"]
        True
    """
    result: dict[str, str] = {}
    for root in dsl.roots:
        if root.pic is not None or not root.children:
            raise UnsupportedDecodeError(f"avro schema: root {root.name!r} must be a group")
        name = go_field_name(root.name)
        schema = _record_schema(root, root.name, resolved, namespace=None, record_name=name)
        result[name] = json.dumps(schema, sort_keys=True, indent=2) + "\n"
    return result


def _record_schema(
    node: FieldNode,
    field_path: str,
    resolved: dict[str, str],
    *,
    namespace: str | None,
    record_name: str,
) -> dict[str, object]:
    # The namespace a *child* group of this record would need (to stay
    # globally unique against a same-named group under some other
    # record) extends this record's own namespace with this record's
    # own name - this record's own namespace (set below) is its
    # ancestors' path only, never including its own name.
    child_namespace = f"{namespace}.{record_name}" if namespace else record_name
    fields = []
    for child in node.children:
        child_path = f"{field_path}.{child.name}"
        fields.append(_field_entry(child, child_path, resolved, namespace=child_namespace))
    schema: dict[str, object] = {"type": "record", "name": record_name, "fields": fields}
    if namespace is not None:
        schema["namespace"] = namespace
    return schema


def _field_entry(
    node: FieldNode,
    field_path: str,
    resolved: dict[str, str],
    *,
    namespace: str | None,
) -> dict[str, object]:
    avro_name = go_field_name(node.name)
    item_type = _item_type(node, field_path, resolved, namespace=namespace, avro_name=avro_name)
    field_type: object = item_type
    if node.occurs is not None:
        field_type = {"type": "array", "items": item_type}
    return {"name": avro_name, "type": field_type, "doc": _doc_for(node)}


def _item_type(
    node: FieldNode,
    field_path: str,
    resolved: dict[str, str],
    *,
    namespace: str | None,
    avro_name: str,
) -> object:
    if node.pic is None and node.children:
        return _record_schema(
            node, field_path, resolved, namespace=namespace, record_name=avro_name
        )
    if node.pic is not None and (
        is_alpha_pic(node.pic) or is_edited_pic(node.pic) or is_national_pic(node.pic)
    ):
        # Edited/national pictures are display-formatting/text only -
        # treated as text, same as a plain alphanumeric field, same
        # convention generate_go()/generate_java() already use.
        return "string"
    resolved_type = resolved[field_path]
    if resolved_type == _DECIMAL_CANDIDATE:
        return {
            "type": "bytes",
            "logicalType": "decimal",
            "precision": node.digits,
            "scale": node.scale,
        }
    return resolved_type


def _doc_for(node: FieldNode) -> str:
    parts = []
    if node.pic is not None:
        parts.append(f"COBOL PIC {node.pic}")
        if node.usage.upper() != "DISPLAY":
            parts.append(node.usage)
    parts.append(f"offset={node.offset}")
    parts.append(f"byte_size={node.byte_size}")
    if node.redefines is not None:
        parts.append(f"REDEFINES {node.redefines}")
    return ", ".join(parts)
