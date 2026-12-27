# LiquidTrade AI — Build Summary and Verification Guide

## Scope

This document records the product capabilities built during the current implementation work. LiquidTrade AI is a local, evidence-first trade-document pre-check foundation. It is not a lender, credit-decision engine, sanctions-clearance service, or automatic approval system.

## 1. Shipment case and document foundation

- Shipment cases with exporter, buyer, commodity, origin, destination, status, and case reference.
- Safe original-document storage with extension, size, and file-signature validation.
- Unique stored filenames; uploaded originals are never edited.
- Active-document versioning: a corrected replacement becomes active, while its prior version remains in audit history.

## 2. Document intelligence

- PDF page/text/block extraction with source page and bounding-box evidence.
- Optional local Tesseract OCR for scanned PDFs and image uploads.
- OCR-derived values are explicitly marked as OCR and require review.
- Deterministic classification and labelled-field extraction for:
  - Commercial Invoice
  - Packing List
  - Bill of Lading
  - Certificate of Origin
  - Insurance Certificate
  - Purchase Order
  - Letter of Credit

## 3. Cross-document pre-check

- Missing document, field mismatch, and semantic wording review findings.
- Invoice, Packing List, Bill of Lading, Purchase Order, and Letter of Credit comparisons.
- Purchase Order checks include quantities, units, currency, values, parties, and goods descriptions.
- Letter of Credit checks include applicant/beneficiary, currency, ports, required documents, shipment dates, and LC expiry-window consistency.
- Similar goods descriptions create an explainable token-overlap warning, not a fabricated AI-confidence score.

## 4. Letter of Credit controls

- Extracts LC number, bank, applicant, beneficiary, amount, dates, ports, Incoterm, and explicitly labelled required documents.
- Creates critical findings when a supported document named in the LC is missing from the active case pack.
- Flags a Bill of Lading shipment date after the LC latest shipment date.
- Flags an LC whose latest shipment date is after its expiry date.

## 5. Configurable rules engine

- Rules are versioned and stored in SQLite.
- Default rules require Commercial Invoice, Packing List, and Bill of Lading.
- Dashboard users can enable/disable rules.
- Dashboard users can add required-document rules and insurance-to-invoice coverage thresholds.
- Rule findings retain the source rule ID and version. Rule updates apply only to future workflow runs.

## 6. Case review, evidence review, and reports

- Case Review dashboard shows document state, workflow state, findings, readiness, and submission checklist.
- Findings can be resolved with a mandatory resolution note.
- Extracted evidence can be confirmed, corrected, or rejected without changing the original source document.
- PDF source evidence can be rendered with its bounding box highlighted.
- PDF and Excel-compatible CSV pre-check reports include case details, active documents, findings, observed values, and resolution notes.

## 7. Submission checklist

- Combines active required-document rules and explicit LC-required documents.
- Tracks required, uploaded, validated, missing, and needs-review document counts.
- Shows each document requirement and why it applies.
- Marks a case ready for submission only when all required documents are validated and no open critical finding exists.
- This is a document-operational indicator, not a financing or credit decision.

## 8. Organization access and roles

- First-run organization administrator setup and local sign-in/sign-out.
- Passwords are salted and hashed using Python scrypt.
- Cases are scoped to the signed-in organization.
- Roles: Admin, Manager, Preparer, Reviewer, and Auditor.
- Role restrictions govern case editing, review actions, and rule management.
- Admins can create organization members and assign roles.
- Legacy unscoped cases are claimed by the first organization during initial setup.

## 9. Case collaboration

- Team comments are stored against a case with author and timestamp.
- Follow-up tasks can be created, assigned, given a due date, and marked completed.
- This supports operational resolution of document issues.

## Manual verification checklist

1. Start the dashboard with `streamlit run app.py`.
2. On a new database, create an organization and initial administrator.
3. Sign in; create a shipment case and upload an Invoice, Packing List, Bill of Lading, Purchase Order, and Letter of Credit.
4. Run Document Pre-Check and inspect critical/warning findings.
5. Confirm Purchase Order and LC values appear in Document Status.
6. Add an LC `Required Documents` clause and verify missing required documents appear as critical findings.
7. Use a BOL shipment date after the LC latest shipment date and verify the date finding.
8. Add/disable a rule in Pre-check Rule Configuration, then rerun the pre-check.
9. Review a field evidence item and save a confirmation, correction, or rejection.
10. Resolve a finding, replace an incorrect document, and rerun the pre-check.
11. Check the submission checklist and download the PDF/CSV reports.
12. Add a case comment and assign/complete a follow-up task.
13. Create a reviewer member as admin; sign in as that user and verify role-limited controls.

## Automated verification

Run:

```powershell
python -m pytest
```

The complete local test suite should pass once all dependencies in `requirements.txt`, including `python-telegram-bot`, are installed. The focused suite run during this build passed 43 tests, including organization access, LC checks, rules, checklists, and collaboration coverage.

## Current limits

- Local authentication is not enterprise SSO, MFA, password-reset, or production session management.
- SQLite and local document storage are for local/development deployment.
- OCR, semantic comparison, rules, and readiness require human review.
- No live vessel tracking, sanctions/KYC screening, lender policy engine, underwriting, credit approval, or payment capability is included.
