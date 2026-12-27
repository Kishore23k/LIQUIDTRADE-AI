"""Validated, versioned rules used by the document pre-check workflow."""

from enum import StrEnum

from pydantic import BaseModel, Field, model_validator

from liquidtrade.models.document_schemas import DocumentType


class RuleType(StrEnum):
    REQUIRED_DOCUMENT = "required_document"
    MINIMUM_FIELD_RATIO = "minimum_field_ratio"


class RuleSeverity(StrEnum):
    WARNING = "warning"
    CRITICAL = "critical"


class ValidationRule(BaseModel):
    rule_id: str = Field(min_length=1, max_length=100)
    name: str = Field(min_length=1, max_length=200)
    description: str = Field(min_length=1, max_length=1000)
    rule_type: RuleType
    severity: RuleSeverity
    configuration: dict[str, object]
    version: int = Field(default=1, ge=1)
    is_active: bool = True

    @model_validator(mode="after")
    def validate_configuration(self) -> "ValidationRule":
        if self.rule_type is RuleType.REQUIRED_DOCUMENT:
            document_type = self.configuration.get("document_type")
            try:
                parsed = DocumentType(str(document_type))
            except ValueError as exc:
                raise ValueError("Required-document rules need a supported document_type") from exc
            if parsed is DocumentType.UNKNOWN:
                raise ValueError("Required-document rules cannot require an unknown type")
        elif self.rule_type is RuleType.MINIMUM_FIELD_RATIO:
            required_keys = {
                "numerator_document_type",
                "numerator_field",
                "denominator_document_type",
                "denominator_field",
                "minimum_ratio",
            }
            missing = required_keys - self.configuration.keys()
            if missing:
                raise ValueError(
                    "Minimum-ratio rules are missing configuration: "
                    + ", ".join(sorted(missing))
                )
            try:
                numerator_type = DocumentType(
                    str(self.configuration["numerator_document_type"])
                )
                denominator_type = DocumentType(
                    str(self.configuration["denominator_document_type"])
                )
                ratio = float(self.configuration["minimum_ratio"])
            except (TypeError, ValueError) as exc:
                raise ValueError("Minimum-ratio rule configuration is invalid") from exc
            if DocumentType.UNKNOWN in {numerator_type, denominator_type} or ratio <= 0:
                raise ValueError("Minimum-ratio rule document types and ratio are invalid")
        return self
