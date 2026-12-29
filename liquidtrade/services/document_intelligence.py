"""Document intelligence: OCR, deterministic extraction, AI enrichment and persistence."""

from __future__ import annotations

import logging
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path
from threading import RLock

import pymupdf

from liquidtrade.database.db import Database
from liquidtrade.models import (
    BillOfLading,
    CommercialInvoice,
    DocumentExtractionResult,
    DocumentRecord,
    DocumentType,
    EvidenceField,
    ExtractionMethod,
    ExtractionStatus,
    PDFExtractionResult,
    PDFExtractionStatus,
    PDFPageText,
    PDFTextBlock,
    PackingList,
    VerificationStatus,
)
from liquidtrade.services.document_classifier import classify_document
from liquidtrade.services.field_extractor import extract_document_fields
from liquidtrade.services.llm_provider import LLMProvider, LLMProviderError
from liquidtrade.services.ocr import OCRAdapter
from liquidtrade.tools.pdf_extractor import extract_pdf_document

logger = logging.getLogger(__name__)


class DocumentIntelligenceService:
    def __init__(
        self,
        database: Database,
        ocr_adapter: OCRAdapter | None = None,
        llm_provider: LLMProvider | None = None,
        llm_timeout_seconds: float = 20.0,
    ) -> None:
        self.database = database
        self.ocr_adapter = ocr_adapter
        self.llm_provider = llm_provider
        self.llm_timeout_seconds = llm_timeout_seconds
        self._lock = RLock()
        self._workflow_lifecycle: dict[str, dict[str, object]] = {}

    def process_document(
        self,
        document: DocumentRecord,
        *,
        persist: bool = True,
        workflow_id: str | None = None,
    ) -> DocumentExtractionResult:
        pdf_result = self._extract_document(document)
        classification = classify_document(pdf_result.pages)
        result = extract_document_fields(document, pdf_result, classification)

        supported_ai_types = {
            DocumentType.COMMERCIAL_INVOICE,
            DocumentType.PACKING_LIST,
            DocumentType.BILL_OF_LADING,
        }

        if (
            self.llm_provider is not None
            and pdf_result.status is PDFExtractionStatus.COMPLETE
            and classification.document_type in supported_ai_types
        ):
            result = self._apply_ai_extraction(result, document, pdf_result)

        result = self._run_deterministic_validation(result)
        self._validate_extraction_identity(document, result)

        if workflow_id is not None and not persist:
            with self._lock:
                lifecycle = self._workflow_lifecycle.setdefault(
                    workflow_id,
                    {"state": "active", "pending": {}},
                )
                if lifecycle["state"] != "active":
                    logger.info(
                        "Discarded extraction for inactive workflow %s, document %s",
                        workflow_id,
                        document.document_id,
                    )
                    return result

                pending = lifecycle["pending"]
                if not isinstance(pending, dict):
                    raise RuntimeError("Invalid workflow extraction lifecycle")

                pending[document.document_id] = result
        else:
            saved = self.database.save_document_extraction(result)
            if workflow_id is not None:
                self.database.link_workflow_extraction(workflow_id, saved)

        logger.info(
            "Processed document %s for case %s with status %s",
            document.document_id,
            document.case_id,
            result.extraction_status.value,
        )
        return result

    def process_documents(
        self,
        documents: list[DocumentRecord],
        *,
        persist: bool = True,
        workflow_id: str | None = None,
    ) -> list[DocumentExtractionResult]:
        return [
            self.process_document(
                document,
                persist=persist,
                workflow_id=workflow_id,
            )
            for document in documents
        ]

    def start_extraction_lifecycle(self, workflow_id: str) -> None:
        with self._lock:
            lifecycle = self._workflow_lifecycle.get(workflow_id)
            if lifecycle is not None and lifecycle["state"] != "discarded":
                lifecycle["state"] = "active"
                lifecycle["pending"] = {}
                return

            self._workflow_lifecycle[workflow_id] = {
                "state": "active",
                "pending": {},
            }

    start_workflow_extraction = start_extraction_lifecycle

    def discard_pending_extractions(self, workflow_id: str) -> None:
        with self._lock:
            self._workflow_lifecycle[workflow_id] = {
                "state": "discarded",
                "pending": {},
            }

    discard_workflow_extractions = discard_pending_extractions
    cleanup_pending_extractions = discard_pending_extractions
    cleanup_workflow_extractions = discard_pending_extractions
    close_extraction_lifecycle = discard_pending_extractions
    close_pending_extractions = discard_pending_extractions

    def flush_pending_extractions(
        self,
        workflow_id: str,
        documents: list[DocumentRecord],
    ) -> list[DocumentExtractionResult]:
        with self._lock:
            lifecycle = self._workflow_lifecycle.get(workflow_id)
            if lifecycle is None or lifecycle["state"] != "active":
                return []

            pending = lifecycle["pending"]
            if not isinstance(pending, dict):
                raise RuntimeError("Invalid workflow extraction lifecycle")

            flushed: list[DocumentExtractionResult] = []

            for document in documents:
                result = pending.pop(document.document_id, None)
                if result is None:
                    continue

                self._validate_extraction_identity(document, result)
                saved = self.database.save_document_extraction(result)
                self.database.link_workflow_extraction(workflow_id, saved)
                flushed.append(saved)

            lifecycle["pending"] = {}
            lifecycle["state"] = "flushed"
            return flushed

    @staticmethod
    def _validate_extraction_identity(
        document: DocumentRecord,
        result: DocumentExtractionResult,
    ) -> None:
        if result.case_id != document.case_id:
            raise ValueError("Extraction case does not match source document")

        if result.source_document_id != document.document_id:
            raise ValueError("Extraction document does not match source document")

        if result.source_filename != document.original_filename:
            raise ValueError("Extraction filename does not match source document")

        for evidence in result.evidence_fields:
            if evidence.source_document_id != document.document_id:
                raise ValueError(
                    "Evidence source does not match the extracted document"
                )
            if evidence.source_filename != document.original_filename:
                raise ValueError(
                    "Evidence filename does not match the extracted document"
                )

    def _run_deterministic_validation(
        self,
        result: DocumentExtractionResult,
    ) -> DocumentExtractionResult:
        warnings = list(result.warnings)
        errors = list(result.errors)
        structured = result.structured_document

        if isinstance(structured, CommercialInvoice):
            line_items = structured.line_items

            if line_items and all(
                item.line_amount is not None for item in line_items
            ):
                calculated = sum(
                    (item.line_amount for item in line_items),
                    Decimal("0"),
                )
                if (
                    structured.subtotal is not None
                    and calculated != structured.subtotal
                ):
                    errors.append(
                        "Line item amounts do not reconcile with the printed subtotal."
                    )

            if structured.subtotal is not None:
                calculated_grand = structured.subtotal
                for amount in (
                    structured.tax,
                    structured.freight,
                    structured.insurance,
                ):
                    if amount is not None:
                        calculated_grand += amount

                if (
                    structured.grand_total is not None
                    and calculated_grand != structured.grand_total
                ):
                    errors.append(
                        "Printed subtotal and charges do not reconcile "
                        "with the printed grand total."
                    )

        if result.extraction_status is ExtractionStatus.FAILED:
            status = ExtractionStatus.FAILED
        elif errors:
            warnings.append(
                "Deterministic validation found discrepancies requiring review."
            )
            status = ExtractionStatus.NEEDS_REVIEW
        else:
            status = result.extraction_status

        return result.model_copy(
            update={
                "errors": errors,
                "warnings": warnings,
                "extraction_status": status,
            }
        )

    def _apply_ai_extraction(
        self,
        deterministic: DocumentExtractionResult,
        document: DocumentRecord,
        pdf_result: PDFExtractionResult,
    ) -> DocumentExtractionResult:
        assert self.llm_provider is not None

        document_text = "\n".join(
            f"PAGE {page.page_number}\n"
            + (
                "\n".join(block.text for block in page.blocks)
                if page.blocks
                else page.text
            )
            for page in pdf_result.pages
        )

        try:
            envelope = self.llm_provider.generate_extraction(
                document_text=document_text,
                document_type_hint=deterministic.document_type.value,
                page_count=pdf_result.page_count,
                timeout_seconds=self.llm_timeout_seconds,
            )
        except LLMProviderError as exc:
            warning = f"AI extraction unavailable: {exc}"
            warnings = list(deterministic.warnings) + [warning]

            status = deterministic.extraction_status
            if (
                deterministic.structured_document is not None
                or status is ExtractionStatus.COMPLETED
            ):
                status = ExtractionStatus.NEEDS_REVIEW

            return deterministic.model_copy(
                update={
                    "warnings": warnings,
                    "extraction_status": status,
                }
            )

        warnings = list(deterministic.warnings)

        if envelope.document_type != deterministic.document_type.value:
            warnings.append(
                "AI document-type response did not match deterministic "
                "classification; AI values were not applied."
            )
            return deterministic.model_copy(
                update={
                    "warnings": warnings,
                    "extraction_status": ExtractionStatus.NEEDS_REVIEW,
                }
            )

        fields_by_name = {
            field.field_name: field
            for field in envelope.fields
        }

        ambiguous_names = set(envelope.ambiguous_fields)
        evidence_by_field: dict[str, EvidenceField] = {}

        for field_name, extracted in fields_by_name.items():
            if extracted.value is None:
                continue

            page_number = extracted.source_page
            if (
                page_number is not None
                and page_number > pdf_result.page_count
            ):
                warnings.append(
                    f"AI evidence for '{field_name}' referenced an invalid "
                    f"page ({page_number}); that evidence was ignored."
                )
                continue

            evidence_by_field[field_name] = EvidenceField(
                field_name=field_name,
                extracted_value=extracted.value,
                normalized_value=extracted.value,
                source_document_id=document.document_id,
                source_filename=document.original_filename,
                page_number=page_number,
                extraction_method=ExtractionMethod.AI,
                confidence_score=None,
                verification_status=(
                    VerificationStatus.NEEDS_REVIEW
                    if extracted.ambiguous or field_name in ambiguous_names
                    else VerificationStatus.EXTRACTED
                ),
            )

        merged_evidence = list(deterministic.evidence_fields)

        for field_name, ai_evidence in evidence_by_field.items():
            existing = [
                item
                for item in merged_evidence
                if item.field_name == field_name
            ]

            if existing:
                deterministic_values = {
                    item.normalized_value
                    for item in existing
                    if item.normalized_value is not None
                }

                ai_value = ai_evidence.normalized_value
                if (
                    deterministic_values
                    and ai_value not in deterministic_values
                ):
                    ai_evidence = ai_evidence.model_copy(
                        update={
                            "verification_status": (
                                VerificationStatus.NEEDS_REVIEW
                            )
                        }
                    )

            merged_evidence.append(ai_evidence)

        if ambiguous_names:
            warnings.append(
                "AI-extracted ambiguous fields require human review: "
                + ", ".join(sorted(ambiguous_names))
            )

        structured = deterministic.structured_document

        try:
            schema_values = self._ai_schema_values(
                structured,
                fields_by_name,
            )

            schema_by_type = {
                DocumentType.COMMERCIAL_INVOICE: CommercialInvoice,
                DocumentType.PACKING_LIST: PackingList,
                DocumentType.BILL_OF_LADING: BillOfLading,
            }

            schema = schema_by_type[deterministic.document_type]
            structured = schema(
                document_type=deterministic.document_type,
                **schema_values,
            )
        except (ValueError, TypeError, InvalidOperation) as exc:
            structured = deterministic.structured_document
            warnings.append(
                "AI values failed schema validation and require human review."
            )
            logger.warning("AI schema merge failed: %s", exc)
        except Exception:
            structured = deterministic.structured_document
            warnings.append(
                "AI values could not be merged into the document schema; "
                "deterministic values were retained."
            )
            logger.exception("Unexpected AI schema merge failure")

        needs_review = (
            bool(ambiguous_names)
            or any(
                item.verification_status is VerificationStatus.NEEDS_REVIEW
                for item in merged_evidence
            )
            or bool(warnings) and warnings != deterministic.warnings
        )

        status = (
            ExtractionStatus.NEEDS_REVIEW
            if needs_review
            else deterministic.extraction_status
        )

        return deterministic.model_copy(
            update={
                "structured_document": structured,
                "evidence_fields": merged_evidence,
                "warnings": warnings,
                "extraction_status": status,
            }
        )

    @staticmethod
    def _ai_schema_values(
        current: object,
        fields: dict[str, object],
    ) -> dict[str, object]:
        if current is None or not hasattr(current, "model_dump"):
            return {}

        values = {
            key: value
            for key, value in current.model_dump().items()
            if key != "document_type" and value is not None
        }

        schema_fields = set(type(current).model_fields)

        decimal_fields = {
            "quantity",
            "total_value",
            "subtotal",
            "tax",
            "freight",
            "insurance",
            "grand_total",
            "unit_price",
            "line_amount",
            "gross_weight",
            "net_weight",
        }
        integer_fields = {"package_count"}
        date_fields = {"document_date", "shipment_date"}

        for field_name, extracted in fields.items():
            if field_name not in schema_fields:
                continue

            value = getattr(extracted, "value", None)
            if value is None:
                continue

            if field_name in decimal_fields:
                try:
                    values[field_name] = Decimal(
                        str(value).replace(",", "").strip()
                    )
                except (InvalidOperation, ValueError):
                    continue
            elif field_name in integer_fields:
                try:
                    values[field_name] = int(
                        str(value).replace(",", "").strip()
                    )
                except ValueError:
                    continue
            elif field_name in date_fields:
                try:
                    values[field_name] = date.fromisoformat(
                        str(value).strip()
                    )
                except ValueError:
                    continue
            else:
                values[field_name] = value

        return values

    def _extract_document(
        self,
        document: DocumentRecord,
    ) -> PDFExtractionResult:
        source = Path(document.storage_path)

        if document.content_type != "application/pdf":
            if self.ocr_adapter is None:
                return PDFExtractionResult(
                    status=PDFExtractionStatus.OCR_REQUIRED,
                    page_count=0,
                    needs_ocr=True,
                    warnings=[
                        "This uploaded image is not processed; "
                        "an OCR/image adapter is not configured."
                    ],
                )

            try:
                text = self.ocr_adapter.extract_page_text(
                    source.read_bytes(),
                    1,
                )
            except (OSError, RuntimeError) as exc:
                return PDFExtractionResult(
                    status=PDFExtractionStatus.FAILED,
                    page_count=0,
                    errors=[f"Could not OCR uploaded image: {exc}"],
                )

            return self._ocr_result_from_page_texts([text])

        try:
            result = extract_pdf_document(source.read_bytes())
        except OSError as exc:
            logger.exception(
                "Could not read stored PDF %s",
                document.document_id,
            )
            return PDFExtractionResult(
                status=PDFExtractionStatus.FAILED,
                page_count=0,
                errors=[f"Could not read stored PDF: {exc}"],
            )

        if (
            result.status is not PDFExtractionStatus.OCR_REQUIRED
            or self.ocr_adapter is None
        ):
            return result

        return self._apply_pdf_ocr(source, result)

    def _apply_pdf_ocr(
        self,
        source: Path,
        extraction: PDFExtractionResult,
    ) -> PDFExtractionResult:
        """OCR image-only pages while retaining selectable PDF text."""
        page_texts = list(extraction.pages)
        failures: list[str] = []
        pdf = None

        try:
            pdf = pymupdf.open(source)

            for index, page_text in enumerate(page_texts):
                if page_text.text.strip() or not page_text.has_images:
                    continue

                try:
                    pixmap = pdf[index].get_pixmap(
                        matrix=pymupdf.Matrix(2, 2),
                        alpha=False,
                    )
                    text = self.ocr_adapter.extract_page_text(
                        pixmap.tobytes("png"),
                        index + 1,
                    )

                    if text:
                        page_texts[index] = page_text.model_copy(
                            update={
                                "text": text,
                                "blocks": [
                                    PDFTextBlock(
                                        page_number=index + 1,
                                        text=text,
                                    )
                                ],
                                "ocr_applied": True,
                            }
                        )
                    else:
                        failures.append(
                            f"OCR returned no text for page {index + 1}"
                        )

                except RuntimeError as exc:
                    failures.append(
                        f"OCR failed on page {index + 1}: {exc}"
                    )

        except Exception as exc:
            failures.append(
                f"Could not rasterize PDF for OCR: {exc}"
            )
        finally:
            if pdf is not None:
                pdf.close()

        if failures:
            return extraction.model_copy(
                update={
                    "pages": page_texts,
                    "warnings": extraction.warnings + failures,
                }
            )

        return self._ocr_result_from_page_texts(
            [page.text for page in page_texts],
            original_pages=page_texts,
        )

    @staticmethod
    def _ocr_result_from_page_texts(
        page_texts: list[str],
        *,
        original_pages: list[PDFPageText] | None = None,
    ) -> PDFExtractionResult:
        pages = original_pages or [
            PDFPageText(
                page_number=index + 1,
                text=text,
                blocks=(
                    [PDFTextBlock(page_number=index + 1, text=text)]
                    if text
                    else []
                ),
                ocr_applied=True,
            )
            for index, text in enumerate(page_texts)
        ]

        if not any(page.text.strip() for page in pages):
            return PDFExtractionResult(
                status=PDFExtractionStatus.OCR_REQUIRED,
                page_count=len(pages),
                pages=pages,
                needs_ocr=True,
                warnings=[
                    "OCR did not find selectable text requiring human review."
                ],
            )

        return PDFExtractionResult(
            status=PDFExtractionStatus.COMPLETE,
            page_count=len(pages),
            pages=pages,
            warnings=[
                "Text was extracted with OCR and should be reviewed."
            ],
        )
