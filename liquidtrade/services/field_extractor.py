"""Deterministic, label-based field extraction with per-value provenance."""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
import re
from typing import TypeVar

from pydantic import BaseModel, ValidationError

from liquidtrade.models import (
    BillOfLading,
    CertificateOfOrigin,
    CommercialInvoice,
    DocumentClassification,
    DocumentExtractionResult,
    DocumentRecord,
    DocumentType,
    EvidenceField,
    ExtractionMethod,
    ExtractionStatus,
    InsuranceCertificate,
    LetterOfCredit,
    ClassificationStatus,
    PDFPageText,
    PackingList,
    PurchaseOrder,
    PDFExtractionResult,
    PDFExtractionStatus,
    VerificationStatus,
)

SchemaT = TypeVar("SchemaT", bound=BaseModel)


@dataclass(frozen=True)
class FieldRule:
    field_name: str
    pattern: re.Pattern[str]
    required: bool = False


def _field(field_name: str, pattern: str, *, required: bool = False) -> FieldRule:
    return FieldRule(
        field_name=field_name,
        pattern=re.compile(pattern, re.IGNORECASE),
        required=required,
    )


_NUMBER = r"(?P<value>\d[\d,]*(?:\.\d+)?)"
_TEXT = r"(?P<value>[^\r\n]{1,300})"
_DOCUMENT_NUMBER = (
    r"(?:invoice|packing\s+list|bill\s+of\s+lading|certificate|document)"
    r"\s*(?:no\.?|number|#)\s*[:#-]?\s*(?P<value>[A-Z0-9][A-Z0-9/-]{0,99})"
)
_DOCUMENT_DATE = (
    r"(?:invoice\s+date|document\s+date|certificate\s+date|date\s+of\s+issue)"
    r"\s*[:#-]\s*(?P<value>\d{4}-\d{2}-\d{2})"
)
_EXPORTER = r"(?:exporter|seller|shipper|consignor)\s*[:#-]\s*" + _TEXT
_IMPORTER = r"(?:importer|buyer|consignee)\s*[:#-]\s*" + _TEXT
_SHIPMENT_REF = (
    r"(?:shipment\s+(?:reference|ref)|shipment\s+number)\s*[:#-]\s*" + _TEXT
)
_GOODS = (
    r"(?:goods\s+description|description\s+of\s+goods|commodity)\s*[:#-]\s*"
    + _TEXT
)
_HS_CODE = r"(?:hs\s+code|harmonized\s+code)\s*[:#-]\s*(?P<value>\d{2,10})"
_QUANTITY = r"quantity\s*[:#-]\s*" + _NUMBER
_UNIT = r"(?:unit(?:\s+of\s+measure(?:ment)?)?|uom)\s*[:#-]\s*" + _TEXT
_CURRENCY = r"currency\s*[:#-]\s*(?P<value>[A-Z]{3})"
_TOTAL_VALUE = (
    r"(?:total(?:\s+invoice)?\s+(?:value|amount)|grand\s+total)"
    r"\s*[:#-]?\s*(?:[A-Z]{3}\s*)?" + _NUMBER
)
_GROSS_WEIGHT = r"gross\s+weight\s*[:#-]\s*" + _NUMBER
_NET_WEIGHT = r"net\s+weight\s*[:#-]\s*" + _NUMBER
_PACKAGE_COUNT = (
    r"(?:package\s+count|packages|package)\s*[:#-]\s*" + _NUMBER
)
_CONTAINER = (
    r"container(?:\s+number|\s+no\.?)?\s*[:#-]\s*"
    r"(?P<value>[A-Z]{4}\s*\d{7})"
)
_PORT_LOADING = r"port\s+of\s+loading\s*[:#-]\s*" + _TEXT
_PORT_DISCHARGE = r"port\s+of\s+discharge\s*[:#-]\s*" + _TEXT
_VESSEL = r"vessel(?:\s+name)?\s*[:#-]\s*" + _TEXT
_VOYAGE = r"voyage(?:\s+number|\s+no\.?)?\s*[:#-]\s*" + _TEXT
_CARGO_RECEIVED = r"(?:cargo\s+received|goods\s+received)\s*(?:date)?\s*[:#-]?\s*(?P<value>\d{4}-\d{2}-\d{2})"
_VESSEL_DEPARTURE = r"(?:vessel\s+departure|departure\s+date|sailing\s+date|shipped\s+on\s+board)\s*[:#-]?\s*(?P<value>\d{4}-\d{2}-\d{2})"
_VESSEL_ARRIVAL = r"(?:vessel\s+arrival|arrival\s+date|eta|estimated\s+arrival)\s*[:#-]?\s*(?P<value>\d{4}-\d{2}-\d{2})"
_CUSTOMS_CLEARANCE = r"(?:customs\s+(?:export|import)\s+clearance|customs\s+clearance)\s*(?:date)?\s*[:#-]?\s*(?P<value>\d{4}-\d{2}-\d{2})"
_DELIVERY = r"(?:delivery\s+(?:confirmation|date)|delivered\s+on)\s*[:#-]?\s*(?P<value>\d{4}-\d{2}-\d{2})"
_COUNTRY_ORIGIN = r"country\s+of\s+origin\s*[:#-]\s*" + _TEXT
_POLICY = r"policy(?:\s+number|\s+no\.?)\s*[:#-]\s*" + _TEXT
_INSURED = r"insured(?:\s+name)?\s*[:#-]\s*" + _TEXT
_INSURED_VALUE = r"insured\s+(?:value|amount)\s*[:#-]?\s*(?:[A-Z]{3}\s*)?" + _NUMBER
_PO_NUMBER = r"(?:purchase\s+order|po)\s*(?:no\.?|number|#)\s*[:#-]?\s*(?P<value>[A-Z0-9][A-Z0-9/-]{0,99})"
_LC_NUMBER = r"(?:letter\s+of\s+credit|lc)\s*(?:no\.?|number|#)\s*[:#-]?\s*(?P<value>[A-Z0-9][A-Z0-9/-]{0,99})"
_DELIVERY_DATE = r"delivery\s+date\s*[:#-]\s*(?P<value>\d{4}-\d{2}-\d{2})"
_EXPIRY_DATE = r"(?:expiry|expiration)\s+date\s*[:#-]\s*(?P<value>\d{4}-\d{2}-\d{2})"
_LATEST_SHIPMENT_DATE = r"latest\s+shipment\s+date\s*[:#-]\s*(?P<value>\d{4}-\d{2}-\d{2})"
_SHIPMENT_DATE = r"shipment\s+date\s*[:#-]\s*(?P<value>\d{4}-\d{2}-\d{2})"
_ISSUING_BANK = r"issuing\s+bank\s*[:#-]\s*" + _TEXT
_APPLICANT = r"applicant\s*[:#-]\s*" + _TEXT
_BENEFICIARY = r"beneficiary\s*[:#-]\s*" + _TEXT
_CREDIT_AMOUNT = r"(?:credit|lc)\s+amount\s*[:#-]?\s*(?:[A-Z]{3}\s*)?" + _NUMBER
_INCOTERMS = r"incoterms?\s*[:#-]\s*(?P<value>[A-Z]{3})"
_PAYMENT_TERMS = r"payment\s+terms?\s*[:#-]\s*" + _TEXT
_REQUIRED_DOCUMENTS = r"required\s+documents?\s*[:#-]\s*" + _TEXT


FIELD_RULES: dict[DocumentType, tuple[FieldRule, ...]] = {
    DocumentType.COMMERCIAL_INVOICE: (
        _field("document_number", _DOCUMENT_NUMBER, required=True),
        _field("document_date", _DOCUMENT_DATE, required=True),
        _field("exporter_name", _EXPORTER, required=True),
        _field("importer_name", _IMPORTER, required=True),
        _field("shipment_reference", _SHIPMENT_REF),
        _field("currency", _CURRENCY, required=True),
        _field("total_value", _TOTAL_VALUE, required=True),
        _field("goods_description", _GOODS),
        _field("hs_code", _HS_CODE),
        _field("quantity", _QUANTITY),
        _field("unit_of_measure", _UNIT),
    ),
    DocumentType.PACKING_LIST: (
        _field("document_number", _DOCUMENT_NUMBER, required=True),
        _field("document_date", _DOCUMENT_DATE),
        _field("exporter_name", _EXPORTER),
        _field("importer_name", _IMPORTER),
        _field("shipment_reference", _SHIPMENT_REF),
        _field("goods_description", _GOODS, required=True),
        _field("hs_code", _HS_CODE),
        _field("quantity", _QUANTITY),
        _field("unit_of_measure", _UNIT),
        _field("gross_weight", _GROSS_WEIGHT, required=True),
        _field("net_weight", _NET_WEIGHT),
        _field("package_count", _PACKAGE_COUNT, required=True),
        _field("container_number", _CONTAINER),
    ),
    DocumentType.BILL_OF_LADING: (
        _field("document_number", _DOCUMENT_NUMBER, required=True),
        _field("document_date", _DOCUMENT_DATE),
        _field("exporter_name", _EXPORTER, required=True),
        _field("importer_name", _IMPORTER, required=True),
        _field("shipment_reference", _SHIPMENT_REF),
        _field("goods_description", _GOODS),
        _field("hs_code", _HS_CODE),
        _field("quantity", _QUANTITY),
        _field("unit_of_measure", _UNIT),
        _field("port_of_loading", _PORT_LOADING, required=True),
        _field("port_of_discharge", _PORT_DISCHARGE, required=True),
        _field("gross_weight", _GROSS_WEIGHT),
        _field("net_weight", _NET_WEIGHT),
        _field("package_count", _PACKAGE_COUNT),
        _field("container_number", _CONTAINER),
        _field("vessel_name", _VESSEL, required=True),
        _field("voyage_number", _VOYAGE),
        _field("cargo_received_date", _CARGO_RECEIVED),
        _field("vessel_departure_date", _VESSEL_DEPARTURE),
        _field("vessel_arrival_date", _VESSEL_ARRIVAL),
        _field("customs_clearance_date", _CUSTOMS_CLEARANCE),
        _field("delivery_confirmation_date", _DELIVERY),
        _field("shipment_date", _SHIPMENT_DATE),
    ),
    DocumentType.CERTIFICATE_OF_ORIGIN: (
        _field("document_number", _DOCUMENT_NUMBER, required=True),
        _field("document_date", _DOCUMENT_DATE),
        _field("exporter_name", _EXPORTER, required=True),
        _field("importer_name", _IMPORTER),
        _field("shipment_reference", _SHIPMENT_REF),
        _field("goods_description", _GOODS, required=True),
        _field("hs_code", _HS_CODE),
        _field("quantity", _QUANTITY),
        _field("unit_of_measure", _UNIT),
        _field("country_of_origin", _COUNTRY_ORIGIN, required=True),
    ),
    DocumentType.INSURANCE_CERTIFICATE: (
        _field("document_number", _DOCUMENT_NUMBER),
        _field("document_date", _DOCUMENT_DATE),
        _field("exporter_name", _EXPORTER),
        _field("importer_name", _IMPORTER),
        _field("shipment_reference", _SHIPMENT_REF),
        _field("goods_description", _GOODS),
        _field("policy_number", _POLICY, required=True),
        _field("insured_name", _INSURED, required=True),
        _field("currency", _CURRENCY, required=True),
        _field("insured_value", _INSURED_VALUE, required=True),
        _field("port_of_loading", _PORT_LOADING),
        _field("port_of_discharge", _PORT_DISCHARGE),
        _field("vessel_name", _VESSEL),
        _field("voyage_number", _VOYAGE),
    ),
    DocumentType.PURCHASE_ORDER: (
        _field("document_number", _PO_NUMBER, required=True),
        _field("document_date", _DOCUMENT_DATE),
        _field("exporter_name", _EXPORTER),
        _field("importer_name", _IMPORTER, required=True),
        _field("goods_description", _GOODS, required=True),
        _field("hs_code", _HS_CODE),
        _field("quantity", _QUANTITY, required=True),
        _field("unit_of_measure", _UNIT),
        _field("currency", _CURRENCY, required=True),
        _field("total_value", _TOTAL_VALUE, required=True),
        _field("incoterms", _INCOTERMS),
        _field("payment_terms", _PAYMENT_TERMS),
        _field("delivery_date", _DELIVERY_DATE),
    ),
    DocumentType.LETTER_OF_CREDIT: (
        _field("document_number", _LC_NUMBER, required=True),
        _field("issuing_bank", _ISSUING_BANK, required=True),
        _field("applicant_name", _APPLICANT, required=True),
        _field("beneficiary_name", _BENEFICIARY, required=True),
        _field("currency", _CURRENCY, required=True),
        _field("credit_amount", _CREDIT_AMOUNT, required=True),
        _field("expiry_date", _EXPIRY_DATE, required=True),
        _field("latest_shipment_date", _LATEST_SHIPMENT_DATE),
        _field("port_of_loading", _PORT_LOADING),
        _field("port_of_discharge", _PORT_DISCHARGE),
        _field("incoterms", _INCOTERMS),
        _field("required_documents", _REQUIRED_DOCUMENTS),
    ),
}

SCHEMA_BY_TYPE: dict[DocumentType, type[BaseModel]] = {
    DocumentType.COMMERCIAL_INVOICE: CommercialInvoice,
    DocumentType.PACKING_LIST: PackingList,
    DocumentType.BILL_OF_LADING: BillOfLading,
    DocumentType.CERTIFICATE_OF_ORIGIN: CertificateOfOrigin,
    DocumentType.INSURANCE_CERTIFICATE: InsuranceCertificate,
    DocumentType.PURCHASE_ORDER: PurchaseOrder,
    DocumentType.LETTER_OF_CREDIT: LetterOfCredit,
}

_DECIMAL_FIELDS = {
    "quantity",
    "total_value",
    "gross_weight",
    "net_weight",
    "insured_value",
    "credit_amount",
}
_INTEGER_FIELDS = {"package_count"}


def _normalize_value(field_name: str, value: str) -> str:
    value = " ".join(value.split())
    if field_name == "currency":
        return value.upper()
    if field_name == "container_number":
        return value.replace(" ", "").upper()
    if field_name in _DECIMAL_FIELDS:
        try:
            return format(Decimal(value.replace(",", "")).normalize(), "f")
        except InvalidOperation:
            return value
    if field_name in _INTEGER_FIELDS:
        try:
            return str(int(value.replace(",", "")))
        except ValueError:
            return value
    return value


def _collect_matches(
    document: DocumentRecord,
    pages: list[PDFPageText],
    rule: FieldRule,
) -> list[EvidenceField]:
    matches: list[
        tuple[
            str,
            str,
            int,
            tuple[float, float, float, float] | None,
            ExtractionMethod,
        ]
    ] = []
    for page in pages:
        for block in page.blocks:
            for match in rule.pattern.finditer(block.text):
                raw_value = match.group("value").strip()
                if raw_value:
                    display_value = raw_value
                    if rule.field_name == "vessel_arrival_date":
                        line_start = block.text.rfind("\n", 0, match.start()) + 1
                        line_end = block.text.find("\n", match.start())
                        if line_end < 0:
                            line_end = len(block.text)
                        matched_line = block.text[line_start:line_end].lower()
                        if "eta" in matched_line or "estimated" in matched_line:
                            display_value = f"ETA: {raw_value}"
                    matches.append(
                        (
                            display_value,
                            _normalize_value(rule.field_name, raw_value),
                            block.page_number,
                            block.bounding_box,
                            (
                                ExtractionMethod.OCR
                                if page.ocr_applied
                                else ExtractionMethod.LABEL_PATTERN
                            ),
                        )
                    )

    evidence: list[EvidenceField] = []
    if not matches:
        if rule.required:
            evidence.append(
                EvidenceField(
                    field_name=rule.field_name,
                    source_document_id=document.document_id,
                    source_filename=document.original_filename,
                    extraction_method=ExtractionMethod.LABEL_PATTERN,
                    verification_status=VerificationStatus.MISSING,
                )
            )
        return evidence

    normalized_values = {item[1] for item in matches}
    verification_status = (
        VerificationStatus.NEEDS_REVIEW
        if len(normalized_values) > 1
        else VerificationStatus.EXTRACTED
    )
    for raw_value, normalized_value, page_number, bounding_box, extraction_method in matches:
        evidence.append(
            EvidenceField(
                field_name=rule.field_name,
                extracted_value=raw_value,
                normalized_value=normalized_value,
                source_document_id=document.document_id,
                source_filename=document.original_filename,
                page_number=page_number,
                bounding_box=bounding_box,
                extraction_method=extraction_method,
                verification_status=verification_status,
            )
        )
    return evidence


def _schema_value(field_name: str, value: str) -> object:
    if field_name in _DECIMAL_FIELDS:
        return Decimal(value)
    if field_name in _INTEGER_FIELDS:
        return int(value)
    if field_name in {
        "document_date",
        "delivery_date",
        "expiry_date",
        "latest_shipment_date",
        "shipment_date",
        "cargo_received_date",
        "vessel_departure_date",
        "vessel_arrival_date",
        "customs_clearance_date",
        "delivery_confirmation_date",
    }:
        return date.fromisoformat(value)
    if field_name == "required_documents":
        return _parse_required_documents(value)
    return value


def _parse_required_documents(value: str) -> list[DocumentType]:
    """Map explicitly named LC document clauses to supported document types only."""
    normalized = " ".join(value.lower().replace("/", " ").split())
    labels = (
        ("commercial invoice", DocumentType.COMMERCIAL_INVOICE),
        ("packing list", DocumentType.PACKING_LIST),
        ("bill of lading", DocumentType.BILL_OF_LADING),
        ("certificate of origin", DocumentType.CERTIFICATE_OF_ORIGIN),
        ("insurance certificate", DocumentType.INSURANCE_CERTIFICATE),
        ("purchase order", DocumentType.PURCHASE_ORDER),
    )
    return [document_type for label, document_type in labels if label in normalized]


def extract_document_fields(
    document: DocumentRecord,
    pdf_result: PDFExtractionResult,
    classification: DocumentClassification,
) -> DocumentExtractionResult:
    """Extract clearly labeled values and retain page/block evidence."""
    warnings = list(pdf_result.warnings)
    errors = list(pdf_result.errors)
    if pdf_result.status is PDFExtractionStatus.FAILED:
        return DocumentExtractionResult(
            case_id=document.case_id,
            source_document_id=document.document_id,
            source_filename=document.original_filename,
            document_type=DocumentType.UNKNOWN,
            classification=classification,
            extraction_status=ExtractionStatus.FAILED,
            pdf_status=pdf_result.status,
            page_count=pdf_result.page_count,
            errors=errors,
            warnings=warnings,
        )

    if classification.status is not ClassificationStatus.CLASSIFIED:
        warnings.append(
            "Document type is unknown or ambiguous; structured fields were not extracted."
        )
        status = (
            ExtractionStatus.UNKNOWN_DOCUMENT
            if classification.status is ClassificationStatus.UNKNOWN
            else ExtractionStatus.NEEDS_REVIEW
        )
        if pdf_result.status is PDFExtractionStatus.OCR_REQUIRED:
            status = ExtractionStatus.OCR_REQUIRED
        return DocumentExtractionResult(
            case_id=document.case_id,
            source_document_id=document.document_id,
            source_filename=document.original_filename,
            document_type=DocumentType.UNKNOWN,
            classification=classification,
            extraction_status=status,
            pdf_status=pdf_result.status,
            page_count=pdf_result.page_count,
            errors=errors,
            warnings=warnings,
        )

    document_type = classification.document_type
    schema = SCHEMA_BY_TYPE[document_type]
    rules = FIELD_RULES[document_type]
    evidence_fields: list[EvidenceField] = []
    schema_values: dict[str, object] = {}
    missing_fields: list[str] = []
    conflicting_fields: set[str] = set()

    for rule in rules:
        field_evidence = _collect_matches(document, pdf_result.pages, rule)
        evidence_fields.extend(field_evidence)
        if not field_evidence:
            continue
        if field_evidence[0].verification_status is VerificationStatus.MISSING:
            missing_fields.append(rule.field_name)
            continue
        normalized_values = {
            item.normalized_value for item in field_evidence
        }
        if len(normalized_values) > 1:
            conflicting_fields.add(rule.field_name)
            continue
        normalized_value = field_evidence[0].normalized_value
        if normalized_value is not None:
            try:
                schema_values[rule.field_name] = _schema_value(
                    rule.field_name, normalized_value
                )
            except (ValueError, InvalidOperation) as exc:
                errors.append(f"Could not normalize {rule.field_name}: {exc}")
                conflicting_fields.add(rule.field_name)
                evidence_fields = [
                    item.model_copy(
                        update={"verification_status": VerificationStatus.NEEDS_REVIEW}
                    )
                    if item.field_name == rule.field_name
                    else item
                    for item in evidence_fields
                ]

    structured_document = None
    try:
        structured_document = schema(
            document_type=document_type,
            **schema_values,
        )
    except ValidationError as exc:
        invalid_fields = {
            str(error["loc"][0])
            for error in exc.errors()
            if error.get("loc")
        }
        errors.extend(
            f"Extracted value failed schema validation for {field_name}"
            for field_name in sorted(invalid_fields)
        )
        conflicting_fields.update(invalid_fields)
        evidence_fields = [
            item.model_copy(
                update={"verification_status": VerificationStatus.NEEDS_REVIEW}
            )
            if item.field_name in invalid_fields
            else item
            for item in evidence_fields
        ]

    if missing_fields:
        warnings.append(f"Required fields not found: {', '.join(missing_fields)}")
    if conflicting_fields:
        warnings.append(
            "Conflicting or invalid labeled values require review: "
            + ", ".join(sorted(conflicting_fields))
        )

    if pdf_result.status is PDFExtractionStatus.OCR_REQUIRED:
        extraction_status = ExtractionStatus.OCR_REQUIRED
    elif missing_fields or conflicting_fields or errors:
        extraction_status = ExtractionStatus.NEEDS_REVIEW
    else:
        extraction_status = ExtractionStatus.COMPLETED

    return DocumentExtractionResult(
        case_id=document.case_id,
        source_document_id=document.document_id,
        source_filename=document.original_filename,
        document_type=document_type,
        classification=classification,
        extraction_status=extraction_status,
        pdf_status=pdf_result.status,
        page_count=pdf_result.page_count,
        structured_document=structured_document,
        evidence_fields=evidence_fields,
        errors=errors,
        warnings=warnings,
    )
