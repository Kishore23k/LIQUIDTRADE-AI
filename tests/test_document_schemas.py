from datetime import date
from decimal import Decimal

import pytest
from pydantic import ValidationError

from liquidtrade.models import (
    BillOfLading,
    CertificateOfOrigin,
    CommercialInvoice,
    DocumentType,
    EvidenceField,
    ExtractionMethod,
    InsuranceCertificate,
    PackingList,
    VerificationStatus,
)


def test_document_schemas_validate_document_specific_fields() -> None:
    invoice = CommercialInvoice(
        document_number="INV-100",
        document_date=date(2026, 11, 30),
        exporter_name="Example Exporter",
        importer_name="UAE Buyer",
        currency="USD",
        total_value=Decimal("25000.00"),
    )
    packing_list = PackingList(
        document_number="PL-100",
        gross_weight=Decimal("500.5"),
        package_count=20,
        container_number="ABCD1234567",
    )
    bill = BillOfLading(
        document_number="BL-100",
        port_of_loading="Mumbai",
        port_of_discharge="Jebel Ali",
        vessel_name="Example Vessel",
        voyage_number="V-22",
    )
    certificate = CertificateOfOrigin(
        document_number="COO-100",
        country_of_origin="India",
    )
    insurance = InsuranceCertificate(
        policy_number="POL-100",
        insured_name="Example Exporter",
        currency="AED",
        insured_value=Decimal("92000"),
    )

    assert invoice.document_type is DocumentType.COMMERCIAL_INVOICE
    assert packing_list.document_type is DocumentType.PACKING_LIST
    assert bill.document_type is DocumentType.BILL_OF_LADING
    assert certificate.document_type is DocumentType.CERTIFICATE_OF_ORIGIN
    assert insurance.document_type is DocumentType.INSURANCE_CERTIFICATE
    assert certificate.quantity is None


@pytest.mark.parametrize(
    "factory",
    [
        lambda: CommercialInvoice(currency="USDD"),
        lambda: CommercialInvoice(total_value=Decimal("-1")),
        lambda: PackingList(package_count=0),
        lambda: PackingList(container_number="bad-container"),
        lambda: BillOfLading(hs_code="X123"),
        lambda: InsuranceCertificate(insured_value=Decimal("-2")),
    ],
)
def test_document_schemas_reject_invalid_values(factory) -> None:
    with pytest.raises(ValidationError):
        factory()


def test_evidence_requires_a_valid_source_and_location() -> None:
    evidence = EvidenceField(
        field_name="total_value",
        extracted_value="25,000.00",
        normalized_value="25000",
        source_document_id="document-1",
        source_filename="invoice.pdf",
        page_number=2,
        bounding_box=(10, 20, 100, 40),
        extraction_method=ExtractionMethod.LABEL_PATTERN,
        verification_status=VerificationStatus.EXTRACTED,
    )

    assert evidence.page_number == 2
    assert evidence.confidence_score is None
    with pytest.raises(ValidationError, match="ordered"):
        EvidenceField(
            field_name="total_value",
            extracted_value="25,000.00",
            normalized_value="25000",
            source_document_id="document-1",
            source_filename="invoice.pdf",
            page_number=1,
            bounding_box=(20, 20, 10, 40),
            extraction_method=ExtractionMethod.LABEL_PATTERN,
            verification_status=VerificationStatus.EXTRACTED,
        )
    with pytest.raises(ValidationError, match="cannot contain"):
        EvidenceField(
            field_name="document_number",
            source_document_id="document-1",
            source_filename="invoice.pdf",
            extraction_method=ExtractionMethod.LABEL_PATTERN,
            verification_status=VerificationStatus.MISSING,
            extracted_value="INV-1",
        )
