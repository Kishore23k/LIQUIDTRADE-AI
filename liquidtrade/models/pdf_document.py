"""Page-aware PDF text extraction results."""

from enum import StrEnum

from pydantic import BaseModel, Field


class PDFExtractionStatus(StrEnum):
    COMPLETE = "complete"
    EMPTY = "empty"
    OCR_REQUIRED = "ocr_required"
    FAILED = "failed"


class PDFTextBlock(BaseModel):
    page_number: int = Field(ge=1)
    text: str = Field(min_length=1)
    bounding_box: tuple[float, float, float, float] | None = None


class PDFPageText(BaseModel):
    page_number: int = Field(ge=1)
    text: str = ""
    blocks: list[PDFTextBlock] = Field(default_factory=list)
    has_images: bool = False
    ocr_applied: bool = False


class PDFExtractionResult(BaseModel):
    status: PDFExtractionStatus
    page_count: int = Field(ge=0)
    pages: list[PDFPageText] = Field(default_factory=list)
    needs_ocr: bool = False
    errors: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
