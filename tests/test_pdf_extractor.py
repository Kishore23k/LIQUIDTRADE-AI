import pymupdf

from liquidtrade.models import PDFExtractionStatus
from liquidtrade.tools.pdf_extractor import (
    PDFExtractionError,
    extract_pdf_document,
    extract_pdf_text,
)


def test_extract_pdf_text_from_bytes() -> None:
    document = pymupdf.open()
    page = document.new_page()
    page.insert_text((72, 72), "LiquidTrade invoice evidence")
    pdf_bytes = document.tobytes()
    document.close()

    assert "LiquidTrade invoice evidence" in extract_pdf_text(pdf_bytes)


def test_extract_pdf_preserves_pages_text_blocks_and_bounding_boxes() -> None:
    document = pymupdf.open()
    first_page = document.new_page()
    first_page.insert_text((72, 72), "First page")
    second_page = document.new_page()
    second_page.insert_text((72, 72), "Second page")
    pdf_bytes = document.tobytes()
    document.close()

    result = extract_pdf_document(pdf_bytes)

    assert result.status is PDFExtractionStatus.COMPLETE
    assert result.page_count == 2
    assert [page.page_number for page in result.pages] == [1, 2]
    assert result.pages[0].blocks[0].page_number == 1
    assert result.pages[0].blocks[0].bounding_box is not None
    assert "Second page" in result.pages[1].text


def test_empty_and_corrupted_pdfs_are_explicit() -> None:
    assert extract_pdf_document(b"").status is PDFExtractionStatus.EMPTY

    empty_pdf = pymupdf.open()
    empty_pdf.new_page()
    empty_bytes = empty_pdf.tobytes()
    empty_pdf.close()
    assert extract_pdf_document(empty_bytes).status is PDFExtractionStatus.EMPTY

    corrupted = extract_pdf_document(b"%PDF-1.7 not a valid document")
    assert corrupted.status is PDFExtractionStatus.FAILED
    assert corrupted.errors
    try:
        extract_pdf_text(b"%PDF-1.7 not a valid document")
    except PDFExtractionError:
        pass
    else:
        raise AssertionError("Text-only extraction should raise for a corrupt PDF")


def test_image_only_pdf_is_marked_as_needing_ocr() -> None:
    document = pymupdf.open()
    page = document.new_page()
    pixmap = pymupdf.Pixmap(
        pymupdf.csRGB, pymupdf.IRect(0, 0, 32, 32), False
    )
    pixmap.clear_with(255)
    page.insert_image(page.rect, pixmap=pixmap)
    pdf_bytes = document.tobytes()
    document.close()

    result = extract_pdf_document(pdf_bytes)

    assert result.status is PDFExtractionStatus.OCR_REQUIRED
    assert result.needs_ocr
    assert not result.pages[0].text
    assert result.pages[0].has_images
