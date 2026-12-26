"""Optional OCR adapters for image-only trade documents."""

from io import BytesIO
from typing import Protocol


class OCRAdapter(Protocol):
    def extract_page_text(self, image_bytes: bytes, page_number: int) -> str:
        """Return OCR text for one rasterized PDF page."""


class TesseractOCRAdapter:
    """Local Tesseract implementation, enabled only through explicit configuration."""

    def __init__(self, executable_path: str | None = None) -> None:
        try:
            import pytesseract
        except ImportError as exc:
            raise RuntimeError(
                "Install pytesseract and the Tesseract executable to enable OCR"
            ) from exc
        self._pytesseract = pytesseract
        if executable_path:
            self._pytesseract.pytesseract.tesseract_cmd = executable_path

    def extract_page_text(self, image_bytes: bytes, page_number: int) -> str:
        try:
            from PIL import Image

            with Image.open(BytesIO(image_bytes)) as image:
                return self._pytesseract.image_to_string(
                    image, config="--oem 1 --psm 6"
                ).strip()
        except Exception as exc:
            raise RuntimeError(f"OCR failed on page {page_number}: {exc}") from exc


def create_ocr_adapter(
    engine: str, executable_path: str | None = None
) -> OCRAdapter | None:
    normalized_engine = engine.strip().lower()
    if normalized_engine in {"", "disabled", "none"}:
        return None
    if normalized_engine == "tesseract":
        return TesseractOCRAdapter(executable_path)
    raise ValueError("OCR_ENGINE must be 'disabled' or 'tesseract'")
