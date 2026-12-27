# LiquidTrade AI — Phase 1 Features and Verification Guide

## Purpose

Phase 1 turns LiquidTrade AI from a case/document store into a usable export-document pre-check foundation. It supports local review of India–UAE shipment packs; it is not a financing-decision, sanctions-clearance, or underwriting system.

## Implemented features

### 1. Document-pack pre-check

- The Document Auditor now checks the default pack: Commercial Invoice, Packing List, and Bill of Lading.
- It raises warnings for missing default documents.
- It checks exporter/importer, goods description, shipment reference, quantity, unit of measure, weights, package count, and container number where applicable.
- Exact normalized mismatches are critical findings with source document and evidence IDs.

### 2. Case Review dashboard

- The Streamlit Case Review screen shows active documents, extraction status, critical issues, warnings, latest workflow state, and a simple readiness percentage.
- Readiness is an operational indicator: 100 minus 25 points for each open critical finding and 10 points for each open warning. It is not a credit, fraud, or financing score.

### 3. Finding resolution and audit history

- Audit findings are persisted in SQLite as open or resolved.
- Reviewers must enter a resolution note before resolving a finding.
- Prior workflow findings remain in history.

### 4. Corrected-document versioning

- A user can replace an active document from Case Review.
- The replacement becomes active for new extraction and pre-check runs.
- The original file stays stored and visible in document version history.
- The system prevents replacing an already inactive document.

### 5. PDF and CSV pre-check reports

- Case Review exports a PDF report and an Excel-compatible CSV report.
- Reports include case data, active documents, readiness, findings, observed values, and resolution notes.

### 6. Optional local OCR

- Image-only PDFs and PNG/JPG/JPEG/TIFF uploads can be processed with optional local Tesseract OCR.
- OCR remains disabled by default.
- Configure `OCR_ENGINE=tesseract` and, on Windows, `TESSERACT_CMD=C:\Program Files\Tesseract-OCR\tesseract.exe` after installing the Tesseract desktop executable.
- OCR-derived evidence is explicitly marked `ocr` and should be reviewed.

### 7. Evidence review and visual provenance

- Reviewers can confirm, correct, or reject individual extracted fields.
- Corrections and notes are stored separately from the original extraction and source file.
- PDF evidence with a bounding box can be previewed with its source region highlighted in red.
- The UI distinguishes direct PDF text from OCR-derived text. No invented confidence percentage is shown.

### 8. Conservative semantic wording check

- Goods descriptions use deterministic token overlap, not an LLM or an AI-confidence score.
- Similar wording, such as `Cotton garments` and `Cotton garment products`, produces a review warning with token similarity.
- Clearly different descriptions remain critical discrepancies.

### 9. Configurable rules engine

- Default versioned rules require a commercial invoice, packing list, and bill of lading.
- Case Review can enable or disable a rule and add required-document rules.
- It can also add a minimum insurance-coverage rule, such as insured value at least 110% of invoice total.
- Findings retain the rule ID and version that created them. Rule updates apply to future pre-check runs and do not rewrite history.

## Installation

```powershell
cd LIQUIDTRADE-AI
python -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
Copy-Item .env.example .env
streamlit run app.py
```

For optional OCR, install the Tesseract executable separately, then edit `.env` as described above.

## Manual verification checklist

1. Create a case in the Streamlit dashboard.
2. Upload a commercial invoice, packing list, and bill of lading. Use a deliberately different quantity in one file.
3. Open Case Review and select the case.
4. Click **Run document pre-check**. Confirm a critical quantity mismatch appears.
5. Inspect an evidence field. Confirm its filename/page are displayed and, for selectable-text PDFs, a red highlighted preview is available.
6. Save an evidence review as confirmed, corrected, or rejected. Confirm it persists after rerunning the page.
7. Resolve an open finding with a resolution note. Confirm the status changes to resolved.
8. Replace the incorrect document. Confirm the new file is active and the old one appears as replaced in version history.
9. Run the pre-check again. Confirm the active replacement is used.
10. Download the PDF and CSV reports. Confirm case details, findings, and resolution notes are present.
11. Open **Pre-check rule configuration**, disable a default requirement or add an insurance-coverage threshold, then run a new pre-check and confirm the rule-specific finding appears.

## Automated verification

Run the supported local test suite:

```powershell
python -m pytest tests/test_agent_core.py tests/test_database.py tests/test_document_intelligence.py tests/test_document_schemas.py tests/test_models.py tests/test_pdf_extractor.py tests/test_precheck_report.py tests/test_workflow.py
```

Expected result for this Phase 1 change set:

```text
38 passed
```

The Telegram tests additionally require `python-telegram-bot`, which is included in `requirements.txt` but was not installed in the current execution environment.

## Limits and safe use

- Do not use readiness, findings, semantic similarity, or OCR output as a financing approval or legal/compliance decision.
- OCR and semantic matches require human review.
- Current checks are deterministic and limited to the supported document types and explicit labels.
- There is no live shipment tracking, sanctions screening, lender policy engine, or automatic underwriting.
