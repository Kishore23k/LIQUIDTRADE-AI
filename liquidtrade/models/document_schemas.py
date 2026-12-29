"""Pydantic schemas for structured export-document data."""

from datetime import date
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Literal, Union

from pydantic import BaseModel, ConfigDict, Field


class DocumentType(StrEnum):
    COMMERCIAL_INVOICE = "commercial_invoice"
    PACKING_LIST = "packing_list"
    BILL_OF_LADING = "bill_of_lading"
    CERTIFICATE_OF_ORIGIN = "certificate_of_origin"
    INSURANCE_CERTIFICATE = "insurance_certificate"
    PURCHASE_ORDER = "purchase_order"
    LETTER_OF_CREDIT = "letter_of_credit"
    UNKNOWN = "unknown"


class BaseDocumentData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    document_number: str | None = Field(default=None, min_length=1, max_length=100)
    document_date: date | None = None
    exporter_name: str | None = Field(default=None, min_length=1, max_length=300)
    importer_name: str | None = Field(default=None, min_length=1, max_length=300)
    shipment_reference: str | None = Field(default=None, max_length=100)
    goods_description: str | None = Field(default=None, max_length=2000)
    hs_code: str | None = Field(default=None, pattern=r"^\d{2,10}$")
    quantity: Decimal | None = Field(default=None, gt=0)
    unit_of_measure: str | None = Field(default=None, max_length=50)

    # Party and trade information
    exporter_address: str | None = Field(default=None, max_length=1000)
    importer_address: str | None = Field(default=None, max_length=1000)
    country_of_origin: str | None = Field(default=None, max_length=100)
    country_of_destination: str | None = Field(default=None, max_length=100)
    port_of_loading: str | None = Field(default=None, max_length=200)
    port_of_discharge: str | None = Field(default=None, max_length=200)
    payment_terms: str | None = Field(default=None, max_length=500)
    incoterms: str | None = Field(default=None, max_length=100)

    # Shipment milestone dates
    cargo_received_date: date | None = None
    vessel_departure_date: date | None = None
    vessel_arrival_date: date | None = None
    customs_clearance_date: date | None = None
    delivery_confirmation_date: date | None = None


class CommercialInvoiceLineItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    description: str | None = Field(default=None, max_length=2000)
    hs_code: str | None = Field(default=None, pattern=r"^\d{2,10}$")
    quantity: Decimal | None = Field(default=None, gt=0)
    unit_of_measure: str | None = Field(default=None, max_length=50)
    unit_price: Decimal | None = Field(default=None, ge=0)
    line_amount: Decimal | None = Field(default=None, ge=0)


class CommercialInvoice(BaseDocumentData):
    document_type: Literal[DocumentType.COMMERCIAL_INVOICE] = (
        DocumentType.COMMERCIAL_INVOICE
    )
    currency: str | None = Field(default=None, pattern=r"^[A-Z]{3}$")
    total_value: Decimal | None = Field(default=None, ge=0)
    subtotal: Decimal | None = Field(default=None, ge=0)
    tax: Decimal | None = Field(default=None, ge=0)
    freight: Decimal | None = Field(default=None, ge=0)
    insurance: Decimal | None = Field(default=None, ge=0)
    grand_total: Decimal | None = Field(default=None, ge=0)
    line_items: list[CommercialInvoiceLineItem] = Field(default_factory=list)


class PackingList(BaseDocumentData):
    document_type: Literal[DocumentType.PACKING_LIST] = DocumentType.PACKING_LIST

    gross_weight: Decimal | None = Field(default=None, ge=0)
    net_weight: Decimal | None = Field(default=None, ge=0)
    package_count: int | None = Field(default=None, gt=0)
    container_number: str | None = Field(
        default=None, pattern=r"^[A-Z]{4}\d{7}$"
    )
    related_invoice_number: str | None = Field(default=None, max_length=100)
    package_type: str | None = Field(default=None, max_length=100)
    dimensions: str | None = Field(default=None, max_length=300)
    marks_and_numbers: str | None = Field(default=None, max_length=1000)


class BillOfLading(BaseDocumentData):
    document_type: Literal[DocumentType.BILL_OF_LADING] = DocumentType.BILL_OF_LADING

    port_of_loading: str | None = Field(default=None, max_length=200)
    port_of_discharge: str | None = Field(default=None, max_length=200)
    gross_weight: Decimal | None = Field(default=None, ge=0)
    net_weight: Decimal | None = Field(default=None, ge=0)
    package_count: int | None = Field(default=None, gt=0)
    container_number: str | None = Field(
        default=None, pattern=r"^[A-Z]{4}\d{7}$"
    )
    vessel_name: str | None = Field(default=None, max_length=200)
    voyage_number: str | None = Field(default=None, max_length=100)
    shipment_date: date | None = None
    notify_party: str | None = Field(default=None, max_length=300)
    place_of_receipt: str | None = Field(default=None, max_length=200)
    place_of_delivery: str | None = Field(default=None, max_length=200)
    container_numbers: list[str] = Field(default_factory=list)
    seal_numbers: list[str] = Field(default_factory=list)


class CertificateOfOrigin(BaseDocumentData):
    document_type: Literal[DocumentType.CERTIFICATE_OF_ORIGIN] = (
        DocumentType.CERTIFICATE_OF_ORIGIN
    )
    country_of_origin: str | None = Field(default=None, max_length=100)


class InsuranceCertificate(BaseDocumentData):
    document_type: Literal[DocumentType.INSURANCE_CERTIFICATE] = (
        DocumentType.INSURANCE_CERTIFICATE
    )
    policy_number: str | None = Field(default=None, max_length=100)
    insured_name: str | None = Field(default=None, max_length=300)
    currency: str | None = Field(default=None, pattern=r"^[A-Z]{3}$")
    insured_value: Decimal | None = Field(default=None, ge=0)
    port_of_loading: str | None = Field(default=None, max_length=200)
    port_of_discharge: str | None = Field(default=None, max_length=200)
    vessel_name: str | None = Field(default=None, max_length=200)
    voyage_number: str | None = Field(default=None, max_length=100)


class PurchaseOrder(BaseDocumentData):
    document_type: Literal[DocumentType.PURCHASE_ORDER] = DocumentType.PURCHASE_ORDER

    currency: str | None = Field(default=None, pattern=r"^[A-Z]{3}$")
    total_value: Decimal | None = Field(default=None, ge=0)
    incoterms: str | None = Field(default=None, max_length=20)
    payment_terms: str | None = Field(default=None, max_length=300)
    delivery_date: date | None = None


class LetterOfCredit(BaseDocumentData):
    document_type: Literal[DocumentType.LETTER_OF_CREDIT] = DocumentType.LETTER_OF_CREDIT

    issuing_bank: str | None = Field(default=None, max_length=300)
    applicant_name: str | None = Field(default=None, max_length=300)
    beneficiary_name: str | None = Field(default=None, max_length=300)
    currency: str | None = Field(default=None, pattern=r"^[A-Z]{3}$")
    credit_amount: Decimal | None = Field(default=None, ge=0)
    expiry_date: date | None = None
    latest_shipment_date: date | None = None
    port_of_loading: str | None = Field(default=None, max_length=200)
    port_of_discharge: str | None = Field(default=None, max_length=200)
    incoterms: str | None = Field(default=None, max_length=20)
    required_documents: list[DocumentType] = Field(default_factory=list)


DocumentData = Annotated[
    Union[
        CommercialInvoice,
        PackingList,
        BillOfLading,
        CertificateOfOrigin,
        InsuranceCertificate,
        PurchaseOrder,
        LetterOfCredit,
    ],
    Field(discriminator="document_type"),
]
