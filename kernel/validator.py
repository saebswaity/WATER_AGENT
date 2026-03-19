"""Schema validation for input and output payloads."""

from typing import Any

import jsonschema


class ValidationError(Exception):
    def __init__(self, message: str, errors: list[str] | None = None):
        super().__init__(message)
        self.errors = errors or []


def validate(payload: dict[str, Any], schema: dict[str, Any]) -> None:
    """Validate a payload against a JSON schema. Raises ValidationError on failure."""
    try:
        jsonschema.validate(instance=payload, schema=schema)
    except jsonschema.ValidationError as e:
        raise ValidationError(
            f"Validation failed: {e.message}",
            errors=[e.message],
        )
    except jsonschema.SchemaError as e:
        raise ValidationError(f"Invalid schema: {e.message}")
