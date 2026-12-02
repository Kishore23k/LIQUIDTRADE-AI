"""Optional OCR adapter interface; no OCR implementation is bundled."""

from typing import Protocol


class OCRAdapter(Protocol):
    def extract_page_text(self, image_bytes: bytes, page_number: int) -> str:
        """Return OCR text for one rasterized PDF page."""
