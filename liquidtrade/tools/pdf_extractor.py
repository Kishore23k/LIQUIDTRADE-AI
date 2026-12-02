"""Read-only, page-aware PDF text extraction using PyMuPDF."""

import logging
from pathlib import Path
from typing import Any

import pymupdf

from liquidtrade.models import (
    PDFExtractionResult,
    PDFExtractionStatus,
    PDFPageText,
    PDFTextBlock,
)

logger = logging.getLogger(__name__)


class PDFExtractionError(RuntimeError):
    """Raised by the legacy text-only helper when a PDF cannot be opened."""


def extract_pdf_document(source: Path | bytes) -> PDFExtractionResult:
    """Extract text blocks and page coordinates without changing the source PDF."""
    if isinstance(source, bytes) and not source:
        return PDFExtractionResult(
            status=PDFExtractionStatus.EMPTY,
            page_count=0,
            errors=["PDF input is empty"],
        )

    try:
        document = (
            pymupdf.open(source)
            if isinstance(source, Path)
            else pymupdf.open(stream=source, filetype="pdf")
        )
    except Exception as exc:
        logger.warning("Could not open PDF source: %s", exc)
        return PDFExtractionResult(
            status=PDFExtractionStatus.FAILED,
            page_count=0,
            errors=[f"Could not open PDF: {exc}"],
        )

    pages: list[PDFPageText] = []
    try:
        for page_index, page in enumerate(document):
            page_number = page_index + 1
            page_dict: dict[str, Any] = page.get_text("dict", sort=True)
            blocks: list[PDFTextBlock] = []
            for block in page_dict.get("blocks", []):
                if block.get("type") != 0:
                    continue
                lines = block.get("lines", [])
                block_text = "\n".join(
                    "".join(span.get("text", "") for span in line.get("spans", []))
                    for line in lines
                ).strip()
                if not block_text:
                    continue
                raw_bbox = block.get("bbox")
                bbox = (
                    (
                        float(raw_bbox[0]),
                        float(raw_bbox[1]),
                        float(raw_bbox[2]),
                        float(raw_bbox[3]),
                    )
                    if raw_bbox is not None and len(raw_bbox) == 4
                    else None
                )
                blocks.append(
                    PDFTextBlock(
                        page_number=page_number,
                        text=block_text,
                        bounding_box=bbox,
                    )
                )
            pages.append(
                PDFPageText(
                    page_number=page_number,
                    text="\n".join(block.text for block in blocks),
                    blocks=blocks,
                    has_images=bool(page.get_images(full=True)),
                )
            )
    except Exception as exc:
        logger.exception("Could not extract PDF page text")
        return PDFExtractionResult(
            status=PDFExtractionStatus.FAILED,
            page_count=len(pages),
            pages=pages,
            errors=[f"Could not extract PDF page text: {exc}"],
        )
    finally:
        document.close()

    if not pages:
        return PDFExtractionResult(
            status=PDFExtractionStatus.EMPTY,
            page_count=0,
            errors=["PDF contains no pages"],
        )

    pages_needing_ocr = [
        page for page in pages if not page.text.strip() and page.has_images
    ]
    if pages_needing_ocr:
        return PDFExtractionResult(
            status=PDFExtractionStatus.OCR_REQUIRED,
            page_count=len(pages),
            pages=pages,
            needs_ocr=True,
            warnings=[
                "One or more image-only pages require OCR; no OCR adapter is configured."
            ],
        )

    if not any(page.text.strip() for page in pages):
        return PDFExtractionResult(
            status=PDFExtractionStatus.EMPTY,
            page_count=len(pages),
            pages=pages,
            warnings=["No selectable text was found in the PDF."],
        )

    return PDFExtractionResult(
        status=PDFExtractionStatus.COMPLETE,
        page_count=len(pages),
        pages=pages,
    )


def extract_pdf_text(source: Path | bytes) -> str:
    """Compatibility helper returning the selectable text from all pages."""
    result = extract_pdf_document(source)
    if result.status is PDFExtractionStatus.FAILED:
        raise PDFExtractionError("; ".join(result.errors))
    return "\n".join(page.text for page in result.pages)
