"""PDF classification, field extraction, evidence creation, and persistence."""

import logging
from pathlib import Path

from liquidtrade.database.db import Database
from liquidtrade.models import (
    DocumentExtractionResult,
    DocumentRecord,
    PDFExtractionResult,
    PDFExtractionStatus,
)
from liquidtrade.services.document_classifier import classify_document
from liquidtrade.services.field_extractor import extract_document_fields
from liquidtrade.tools.pdf_extractor import extract_pdf_document

logger = logging.getLogger(__name__)


class DocumentIntelligenceService:
    def __init__(self, database: Database) -> None:
        self.database = database

    def process_document(
        self, document: DocumentRecord
    ) -> DocumentExtractionResult:
        pdf_result = self._extract_pdf(document)
        classification = classify_document(pdf_result.pages)
        result = extract_document_fields(document, pdf_result, classification)
        self.database.save_document_extraction(result)
        logger.info(
            "Processed document %s for case %s with status %s",
            document.document_id,
            document.case_id,
            result.extraction_status.value,
        )
        return result

    def process_documents(
        self, documents: list[DocumentRecord]
    ) -> list[DocumentExtractionResult]:
        return [self.process_document(document) for document in documents]

    @staticmethod
    def _extract_pdf(document: DocumentRecord) -> PDFExtractionResult:
        if document.content_type != "application/pdf":
            return PDFExtractionResult(
                status=PDFExtractionStatus.OCR_REQUIRED,
                page_count=0,
                needs_ocr=True,
                warnings=[
                    "This uploaded image is not processed; an OCR/image adapter is not configured."
                ],
            )
        try:
            return extract_pdf_document(Path(document.storage_path).read_bytes())
        except OSError as exc:
            logger.exception(
                "Could not read stored PDF %s", document.document_id
            )
            return PDFExtractionResult(
                status=PDFExtractionStatus.FAILED,
                page_count=0,
                errors=[f"Could not read stored PDF: {exc}"],
            )
