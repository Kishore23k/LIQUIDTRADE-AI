"""Render a temporary, highlighted preview for source-linked PDF evidence."""

from pathlib import Path

import pymupdf

from liquidtrade.models import EvidenceField


def render_evidence_preview(document_path: Path, evidence: EvidenceField) -> bytes | None:
    """Return a PNG preview with the evidence bounding box; never alters the original."""
    if evidence.page_number is None or evidence.bounding_box is None:
        return None
    pdf = pymupdf.open(document_path)
    try:
        if evidence.page_number > pdf.page_count:
            return None
        page = pdf[evidence.page_number - 1]
        page.draw_rect(
            pymupdf.Rect(evidence.bounding_box), color=(1, 0, 0), width=2, overlay=True
        )
        return page.get_pixmap(matrix=pymupdf.Matrix(1.5, 1.5), alpha=False).tobytes("png")
    finally:
        pdf.close()
