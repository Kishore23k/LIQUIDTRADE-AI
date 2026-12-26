"""Portable pre-check reports for sharing a case review outside LiquidTrade."""

import csv
from io import StringIO
import textwrap
from typing import Any

import pymupdf

from liquidtrade.models import DocumentRecord, ShipmentCase


def calculate_readiness(findings: list[dict[str, object]]) -> int:
    """Return the same simple readiness score shown in the case-review UI."""
    open_findings = [finding for finding in findings if finding.get("status") == "open"]
    critical_count = sum(
        finding.get("severity") == "critical" for finding in open_findings
    )
    warning_count = sum(
        finding.get("severity") == "warning" for finding in open_findings
    )
    return max(0, 100 - (25 * critical_count) - (10 * warning_count))


def build_precheck_csv(
    case: ShipmentCase,
    documents: list[DocumentRecord],
    findings: list[dict[str, object]],
) -> str:
    """Build an Excel-compatible CSV report with case, document, and finding rows."""
    output = StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(["LiquidTrade AI Document Pre-Check Report"])
    writer.writerow(["Case reference", case.case_reference])
    writer.writerow(["Exporter", case.exporter_name])
    writer.writerow(["Buyer", case.buyer_name or ""])
    writer.writerow(["Route", f"{case.origin or '—'} → {case.destination or '—'}"])
    writer.writerow(["Pre-check readiness", f"{calculate_readiness(findings)}%"])
    writer.writerow([])
    writer.writerow(["Active documents"])
    writer.writerow(["Filename", "Content type", "Size (bytes)", "Uploaded at"])
    for document in documents:
        writer.writerow(
            [
                document.original_filename,
                document.content_type,
                document.size_bytes,
                document.uploaded_at.isoformat(),
            ]
        )
    writer.writerow([])
    writer.writerow(["Findings"])
    writer.writerow(
        [
            "Severity",
            "Status",
            "Check",
            "Field",
            "Finding",
            "Token similarity",
            "Observed values",
            "Resolution note",
        ]
    )
    for finding in findings:
        observed_values = finding.get("observed_values", {})
        observed_text = "; ".join(
            f"{filename}: {value}"
            for filename, value in (
                observed_values.items()
                if isinstance(observed_values, dict)
                else []
            )
        )
        writer.writerow(
            [
                finding.get("severity", ""),
                finding.get("status", ""),
                finding.get("check_type", ""),
                finding.get("field_name", ""),
                finding.get("message", ""),
                (
                    f"{float(finding['token_similarity']):.2%}"
                    if finding.get("token_similarity") is not None
                    else ""
                ),
                observed_text,
                finding.get("resolution_note", "") or "",
            ]
        )
    return output.getvalue()


def build_precheck_pdf(
    case: ShipmentCase,
    documents: list[DocumentRecord],
    findings: list[dict[str, object]],
) -> bytes:
    """Build a compact PDF report without modifying any uploaded original."""
    document = pymupdf.open()
    page = document.new_page()
    y_position = 54.0

    def write_line(text: str, *, bold: bool = False) -> None:
        nonlocal page, y_position
        font_size = 14 if bold else 9
        for line in textwrap.wrap(text, width=105) or [""]:
            if y_position > 790:
                page = document.new_page()
                y_position = 54.0
            page.insert_text(
                (42, y_position),
                line,
                fontsize=font_size,
                fontname="hebo" if bold else "helv",
            )
            y_position += 20 if bold else 13

    readiness = calculate_readiness(findings)
    write_line("LiquidTrade AI Document Pre-Check Report", bold=True)
    write_line(f"Case: {case.case_reference}")
    write_line(f"Exporter: {case.exporter_name}")
    write_line(f"Buyer: {case.buyer_name or '—'}")
    write_line(f"Route: {case.origin or '—'} → {case.destination or '—'}")
    write_line(f"Pre-check readiness: {readiness}%")
    write_line("")
    write_line("Active documents", bold=True)
    if not documents:
        write_line("No active documents.")
    for uploaded_document in documents:
        write_line(
            f"• {uploaded_document.original_filename} "
            f"({uploaded_document.content_type}, {uploaded_document.size_bytes:,} bytes)"
        )
    write_line("")
    write_line("Findings", bold=True)
    if not findings:
        write_line("No findings were reported by the latest pre-check.")
    for finding in findings:
        write_line(
            f"[{str(finding.get('severity', 'info')).upper()} · "
            f"{str(finding.get('status', 'open')).upper()}] "
            f"{finding.get('message', '')}"
        )
        if finding.get("token_similarity") is not None:
            write_line(
                f"  Token similarity: {float(finding['token_similarity']):.0%} "
                "(deterministic text overlap, not AI confidence)"
            )
        observed_values: Any = finding.get("observed_values", {})
        if isinstance(observed_values, dict):
            for filename, value in observed_values.items():
                write_line(f"  {filename}: {value}")
        resolution_note = finding.get("resolution_note")
        if resolution_note:
            write_line(f"  Resolution: {resolution_note}")

    report = document.tobytes()
    document.close()
    return report
