"""Base model with the single serialization policy for the whole workspace.

Every DTO at a package boundary inherits :class:`common.models.BaseModel`. The
policy, in one place:

- **Field casing** — field names are emitted verbatim (snake_case for
  quickstart-added fields, source-verbatim names such as ``CustomerID`` for
  dataset columns). No aliasing, no case transformation, anywhere.
- **Datetime format** — ISO 8601 (Pydantic's default), timezone-aware UTC
  preferred.
- **Enum encoding** — enums serialize as their value (``"VALIDATION_ERROR"``,
  not ``ErrorCode.VALIDATION_ERROR``).
- **Null handling** — ``None`` is emitted as ``null``, never omitted. The
  frozen HTTP contract uses required-nullable fields (``anyOf: [T, "null"]``),
  so a field that drops out of the payload when null is a contract violation.
- **Unknown fields** — ``extra="forbid"``: a payload carrying a field the model
  does not declare is a validation error, not a silent drop. This is what keeps
  producer/consumer drift loud instead of invisible.
"""

from __future__ import annotations

from pydantic import BaseModel as PydanticBaseModel
from pydantic import ConfigDict


class BaseModel(PydanticBaseModel):
    """Base for every DTO crossing a package boundary. See module docstring."""

    model_config = ConfigDict(extra="forbid")
