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


class CommercialInvoice(BaseDocumentData):
    document_type: Literal[DocumentType.COMMERCIAL_INVOICE] = (
        DocumentType.COMMERCIAL_INVOICE
    )
    currency: str | None = Field(default=None, pattern=r"^[A-Z]{3}$")
    total_value: Decimal | None = Field(default=None, ge=0)


class PackingList(BaseDocumentData):
    document_type: Literal[DocumentType.PACKING_LIST] = DocumentType.PACKING_LIST
    gross_weight: Decimal | None = Field(default=None, ge=0)
    net_weight: Decimal | None = Field(default=None, ge=0)
    package_count: int | None = Field(default=None, gt=0)
    container_number: str | None = Field(
        default=None, pattern=r"^[A-Z]{4}\d{7}$"
    )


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


DocumentData = Annotated[
    Union[
        CommercialInvoice,
        PackingList,
        BillOfLading,
        CertificateOfOrigin,
        InsuranceCertificate,
    ],
    Field(discriminator="document_type"),
]
