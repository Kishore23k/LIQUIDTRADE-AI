"""Deterministic, explainable evaluation of configurable pre-check rules."""

from decimal import Decimal, InvalidOperation

from liquidtrade.models import (
    DocumentExtractionResult,
    DocumentType,
    VerificationStatus,
)
from liquidtrade.models.validation_rule import RuleType, ValidationRule
from liquidtrade.services.document_consistency import DocumentAuditCheck


class RuleEngine:
    def evaluate(
        self,
        rules: list[ValidationRule],
        extractions: list[DocumentExtractionResult],
    ) -> list[DocumentAuditCheck]:
        findings: list[DocumentAuditCheck] = []
        for rule in rules:
            if not rule.is_active:
                continue
            if rule.rule_type is RuleType.REQUIRED_DOCUMENT:
                finding = self._evaluate_required_document(rule, extractions)
            else:
                finding = self._evaluate_minimum_field_ratio(rule, extractions)
            if finding is not None:
                findings.append(finding)
        return findings

    @staticmethod
    def _rule_check(
        rule: ValidationRule,
        message: str,
        **values: object,
    ) -> DocumentAuditCheck:
        return DocumentAuditCheck(
            check_type=f"rule_{rule.rule_type.value}",
            severity=rule.severity.value,
            message=message,
            rule_id=rule.rule_id,
            rule_version=rule.version,
            **values,
        )

    def _evaluate_required_document(
        self,
        rule: ValidationRule,
        extractions: list[DocumentExtractionResult],
    ) -> DocumentAuditCheck | None:
        required_type = DocumentType(str(rule.configuration["document_type"]))
        if any(extraction.document_type is required_type for extraction in extractions):
            return None
        return self._rule_check(
            rule,
            f"{required_type.value.replace('_', ' ').title()} is required by rule: {rule.name}.",
        )

    def _evaluate_minimum_field_ratio(
        self,
        rule: ValidationRule,
        extractions: list[DocumentExtractionResult],
    ) -> DocumentAuditCheck | None:
        config = rule.configuration
        numerator_type = DocumentType(str(config["numerator_document_type"]))
        denominator_type = DocumentType(str(config["denominator_document_type"]))
        numerator_field = str(config["numerator_field"])
        denominator_field = str(config["denominator_field"])
        minimum_ratio = Decimal(str(config["minimum_ratio"]))
        numerator_values = self._field_values(extractions, numerator_type, numerator_field)
        denominator_values = self._field_values(extractions, denominator_type, denominator_field)
        if not numerator_values or not denominator_values:
            return None
        numerator = numerator_values[0]
        denominator = denominator_values[0]
        try:
            actual_ratio = numerator[1] / denominator[1]
        except (InvalidOperation, ZeroDivisionError):
            return None
        if actual_ratio >= minimum_ratio:
            return None
        return self._rule_check(
            rule,
            (
                f"{numerator_field.replace('_', ' ').title()} is {actual_ratio:.2%} of "
                f"{denominator_field.replace('_', ' ').title()}, below the required "
                f"{minimum_ratio:.2%} in rule: {rule.name}."
            ),
            field_name=numerator_field,
            document_ids=[numerator[2].source_document_id, denominator[2].source_document_id],
            evidence_ids=[numerator[0], denominator[0]],
            observed_values={
                numerator[2].source_filename: str(numerator[1]),
                denominator[2].source_filename: str(denominator[1]),
            },
        )

    @staticmethod
    def _field_values(
        extractions: list[DocumentExtractionResult],
        document_type: DocumentType,
        field_name: str,
    ) -> list[tuple[str, Decimal, DocumentExtractionResult]]:
        values = []
        for extraction in extractions:
            if extraction.document_type is not document_type:
                continue
            for evidence in extraction.evidence_fields:
                if (
                    evidence.field_name != field_name
                    or evidence.verification_status is not VerificationStatus.EXTRACTED
                    or evidence.normalized_value is None
                ):
                    continue
                try:
                    values.append(
                        (evidence.evidence_id, Decimal(evidence.normalized_value), extraction)
                    )
                except InvalidOperation:
                    continue
        return values
