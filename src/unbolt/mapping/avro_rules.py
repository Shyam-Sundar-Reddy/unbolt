"""Avro integer/decimal candidate rules (decision 0013, goal.md §8 Q13).

Avro only has two native integer widths (`int`/`long`) and no
arbitrary-precision integer type, but its `decimal` logical type
(`bytes` + a `precision`/`scale` pair) has no overflow ceiling the way
`int`/`long` do - so the integer ladder's own "too big" rung reuses it
with `scale=0`, exactly the same fixed label decision 0013 already
settled on for genuine decimal fields. `avro/schema.py` has exactly
one code path for both: read `FieldNode.digits`/`.scale` directly,
never parsed back out of this module's own candidate names.
"""

from unbolt.datatypes import TypeFacts
from unbolt.mapping.integer_ladder import TypeSpec, evaluate_integer_ladder
from unbolt.mapping.model import Candidate

# goal.md §5.7-style ladder: int (32-bit) -> long (64-bit) -> decimal
# (bytes + logicalType=decimal, scale=0 - an exact arbitrary-precision
# integer, valid Avro). The pseudo-bound mirrors go_rules.py's own
# big.Int rung exactly - arbitrary precision has no real max, but a
# concrete number lets it share the same range-fit check as every
# other rung.
AVRO_INTEGER_LADDER: tuple[TypeSpec, ...] = (
    TypeSpec("int", -2147483648, 2147483647),
    TypeSpec("long", -(2**63), 2**63 - 1),
    TypeSpec("decimal", -(10**40 - 1), 10**40 - 1),
)


def avro_integer_candidates(facts: TypeFacts) -> tuple[Candidate, ...]:
    return evaluate_integer_ladder(facts, AVRO_INTEGER_LADDER, "avro-int")


def avro_decimal_candidates(facts: TypeFacts) -> tuple[Candidate, ...]:
    """decision 0013: always Avro's native decimal logical type, never float."""
    del facts  # every decimal field gets the same three candidates
    return (
        Candidate(
            "float",
            "invalid",
            "avro-decimal-float",
            "float cannot represent a decimal field exactly; rejected by default (hard rule)",
        ),
        Candidate(
            "double",
            "invalid",
            "avro-decimal-double",
            "double cannot represent a decimal field exactly; rejected by default (hard rule)",
        ),
        Candidate(
            "decimal",
            "valid",
            "avro-decimal-logical-type",
            "Avro's bytes+decimal logical type holds any precision and scale exactly, "
            "independent of what Go/Java chose for this field (decision 0013)",
        ),
    )
