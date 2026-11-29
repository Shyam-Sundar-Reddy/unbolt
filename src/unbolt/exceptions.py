class UnboltError(Exception):
    """Base class for every error unbolt raises on purpose."""


class InvalidInputError(UnboltError):
    """The input copybook is empty, unreadable, or has an invalid setting."""


class InputTooLargeError(UnboltError):
    """The input copybook exceeds the configured size limit."""


class UnsupportedPictureError(UnboltError):
    """A field has no defined numeric range (it's a group or alphanumeric)."""


class SchemaVersionError(UnboltError):
    """A serialized DSL's version does not match what was expected."""


class UnknownTargetError(UnboltError):
    """recommend_mappings() was asked for a target with no rule set."""


class InvalidChoiceError(UnboltError):
    """An override picked a type that wasn't among the field's candidates."""


class UnapprovedMappingError(UnboltError):
    """A field has no override and no valid candidate to default to."""


class RecordLengthMismatchError(UnboltError):
    """A record's byte length doesn't match its layout (decision 0010:
    reject by default, never a silent best-effort decode)."""


class InvalidSignNibbleError(UnboltError):
    """A signed DISPLAY field's overpunched last byte has a zone nibble
    that isn't a recognized sign (C/D) or unsigned zone (F), or a
    non-digit byte appears where a digit was expected."""


class UnsupportedDecodeError(UnboltError):
    """The field or clause combination isn't decodable yet (COMP-1/
    COMP-2 - no safe default, goal.md §5.4; edited/national fields;
    OCCURS tables - later Phase 8 slices)."""


class RdwHeaderError(UnboltError):
    """An RDW (Record Descriptor Word) header is malformed: shorter
    than 4 bytes, declares a length under 4 or past the end of the
    buffer, or its reserved bytes are non-zero (a spanned-record
    segment descriptor - spanned records aren't supported)."""


class UnknownCompatibilityModeError(UnboltError):
    """satisfies_mode() was asked about a mode other than 'backward',
    'forward', or 'full'."""


class IncompatibleChangeError(UnboltError):
    """classify_compatibility()'s verdict for two record versions does
    not satisfy the compatibility mode the caller required."""


class InvalidVariantConfigError(UnboltError):
    """A variant config's JSON shape is malformed (decision 0012), or
    it doesn't match the copybooks it's validated against (a
    referenced variant is missing, the discriminator field isn't
    present or is ambiguous in one of them, or it has a different
    offset/type across variants - runtime dispatch needs it identical
    everywhere)."""


class UnknownVariantError(UnboltError):
    """select_variant() decoded a discriminator value that matches no
    configured variant, and the config's unknown_variant policy is
    "reject" (use "passthrough" to get a VariantSelection with
    variant_name=None and the raw bytes preserved instead)."""


class InvalidConfluentEnvelopeError(UnboltError):
    """Confluent wire-format bytes are too short to hold the 5-byte
    header (1 magic byte + 4-byte schema ID), or the magic byte isn't
    0x00 - never decoded on a best-effort basis."""


class SchemaRegistryError(UnboltError):
    """A Schema Registry REST call failed (non-2xx response, or the
    transport itself raised) - wraps the underlying httpx exception so
    every error this project raises stays rooted at UnboltError,
    rather than leaking a third-party exception type to callers."""
