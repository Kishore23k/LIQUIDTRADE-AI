"""PDF classification, field extraction, evidence creation, and persistence."""

import logging
from pathlib import Path
from threading import RLock

import pymupdf

from liquidtrade.database.db import Database
from liquidtrade.models import (
    DocumentExtractionResult,
    DocumentRecord,
    PDFExtractionResult,
    PDFExtractionStatus,
    PDFPageText,
    PDFTextBlock,
)
from liquidtrade.services.document_classifier import classify_document
from liquidtrade.services.field_extractor import extract_document_fields
from liquidtrade.services.ocr import OCRAdapter
from liquidtrade.tools.pdf_extractor import extract_pdf_document

logger = logging.getLogger(__name__)


class DocumentIntelligenceService:
    def __init__(self, database: Database, ocr_adapter: OCRAdapter | None = None) -> None:
        self.database = database
        self.ocr_adapter = ocr_adapter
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
        self._validate_extraction_identity(document, result)

        if workflow_id is not None and not persist:
            with self._lock:
                lifecycle = self._workflow_lifecycle.setdefault(
                    workflow_id, {"state": "active", "pending": {}}
                )
                if lifecycle["state"] != "active":
                    logger.info(
                        "Discarded extraction for workflow %s and document %s",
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
            selected_ids = {document.document_id for document in documents}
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
                raise ValueError("Evidence source does not match the extracted document")
            if evidence.source_filename != document.original_filename:
                raise ValueError("Evidence filename does not match the extracted document")

    def _extract_document(self, document: DocumentRecord) -> PDFExtractionResult:
        source = Path(document.storage_path)
        if document.content_type != "application/pdf":
            if self.ocr_adapter is None:
                return PDFExtractionResult(
                    status=PDFExtractionStatus.OCR_REQUIRED,
                    page_count=0,
                    needs_ocr=True,
                    warnings=[
                        "This uploaded image is not processed; an OCR/image adapter is not configured."
                    ],
                )
            try:
                text = self.ocr_adapter.extract_page_text(source.read_bytes(), 1)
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
                "Could not read stored PDF %s", document.document_id
            )
            return PDFExtractionResult(
                status=PDFExtractionStatus.FAILED,
                page_count=0,
                errors=[f"Could not read stored PDF: {exc}"],
            )
        if result.status is not PDFExtractionStatus.OCR_REQUIRED or self.ocr_adapter is None:
            return result
        return self._apply_pdf_ocr(source, result)

    def _apply_pdf_ocr(
        self, source: Path, extraction: PDFExtractionResult
    ) -> PDFExtractionResult:
        """OCR only image-only pages, retaining selectable text from all other pages."""
        page_texts = list(extraction.pages)
        failures: list[str] = []
        try:
            pdf = pymupdf.open(source)
            for index, page_text in enumerate(page_texts):
                if page_text.text.strip() or not page_text.has_images:
                    continue
                try:
                    pixmap = pdf[index].get_pixmap(matrix=pymupdf.Matrix(2, 2), alpha=False)
                    text = self.ocr_adapter.extract_page_text(pixmap.tobytes("png"), index + 1)
                    if text:
                        page_texts[index] = page_text.model_copy(
                            update={
                                "text": text,
                                "blocks": [
                                    PDFTextBlock(page_number=index + 1, text=text)
                                ],
                                "ocr_applied": True,
                            }
                        )
                    else:
                        failures.append(f"OCR returned no text for page {index + 1}")
                except RuntimeError as exc:
                    failures.append(str(exc))
        except Exception as exc:
            failures.append(f"Could not rasterize PDF for OCR: {exc}")
        finally:
            try:
                pdf.close()
            except UnboundLocalError:
                pass

        if failures:
            return extraction.model_copy(
                update={
                    "pages": page_texts,
                    "warnings": extraction.warnings + failures,
                }
            )
        return self._ocr_result_from_page_texts(
            [page.text for page in page_texts], original_pages=page_texts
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
                blocks=[PDFTextBlock(page_number=index + 1, text=text)] if text else [],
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
                warnings=["OCR did not find selectable text requiring human review."],
            )
        return PDFExtractionResult(
            status=PDFExtractionStatus.COMPLETE,
            page_count=len(pages),
            pages=pages,
            warnings=["Text was extracted with OCR and should be reviewed."],
        )
