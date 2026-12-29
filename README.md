# LiquidTrade AI

A local trade-finance intelligence foundation for India–UAE export shipment
cases, original documents, evidence extraction, and bounded agent-interface
executions. Streamlit remains the internal admin dashboard. Telegram is the
first customer-facing messaging adapter; the core workflow is channel-neutral.
This is not a financing decision system.

## Requirements

- Python 3.12
- `pip`
- A Telegram bot token only if running the Telegram adapter
- Optional `GEMINI_API_KEY` for Gemini extraction

## Install and run

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
cp .env.example .env
streamlit run app.py
```

The app creates the SQLite database and upload directory on first run. Defaults
are `data/liquidtrade.db` and `data/uploads/`. Configure alternate paths,
`MAX_UPLOAD_SIZE_MB`, and `LOG_LEVEL` in `.env`.

To start Telegram long polling, set `TELEGRAM_BOT_TOKEN` in the ignored `.env`
file and run:

```bash
python run_telegram_bot.py
```

In a private chat, use `/newcase <exporter name>`, send a PDF, then use
`/status`. `/case <case reference>` switches only among cases already linked to
that Telegram user and private conversation. Only PDFs within the configured
upload limit are accepted. Telegram identity uses provider user/chat IDs, not
usernames; group chats are rejected. The adapter downloads Telegram files and
routes normalized messages to the channel-independent router. No live bot
connection has been tested as part of this implementation.

Run the test suite with:

```bash
pytest
```

## Project structure

```text
app.py                         Streamlit dashboard and user interaction
run_telegram_bot.py            Telegram long-polling entry point
liquidtrade/
  agents/                      Shared execution contract and four agents
  channels/                    Channel contracts, router, Telegram adapter
  config.py                    Environment configuration and logging
  database/db.py               SQLite cases, evidence, channel links, and history
  models/                      Pydantic case, document, evidence, and agent models
  orchestrator/workflow.py     Case management and ordered agent coordination
  services/                    Document classification, extraction, storage, OCR seam
  tools/                       PDF extraction and allow-listed typed tool registry
tests/                         Unit and integration tests using synthetic documents
```

The Streamlit app calls the orchestrator, which uses the SQLite repository and
document-storage service. The orchestrator creates ordered agent tasks, passes
validated Pydantic inputs, enforces task dependencies, persists each attempt,
and collects structured results. The orchestrator is not an agent.

Document intelligence processes PDFs page by page, retaining text blocks and
coordinates. Deterministic keyword rules classify supported document types;
label-based extraction validates typed fields and stores field-level evidence
with source document, filename, page, and bounding box where available.
Unknown, missing, conflicting, invalid, and image-only values are explicitly
marked for review. Optional local Tesseract OCR can be enabled for scanned
PDFs and images; OCR-derived values are marked as such and still require review.
No confidence score is fabricated.
SQLite stores extraction runs and evidence rows without changing uploaded
originals.

The channel-neutral message models and router live in `liquidtrade/channels`.
The Telegram adapter contains Bot API update handling and file download code;
it calls the same router and workflow services that a future WhatsApp adapter
can use. The core agent implementations do not import Telegram code.

## Current scope and placeholders

- Implemented: case creation/listing, metadata persistence, document upload,
  extension/content/size checks, unique stored filenames, case status changes,
  page-wise selectable-text PDF extraction, deterministic classification for
  five document types, label-based typed field extraction with evidence, and
  replacement-document version history. A replacement becomes active for new
  checks while the original remains stored for audit history. Case review can
  export the latest active-document and finding summary as PDF or CSV. Reviewers
  can confirm, correct, or reject extracted evidence without changing originals.
  The document auditor also raises a review warning when goods descriptions use
  similar wording based on deterministic token overlap; it does not treat this
  as an automatic match or an AI confidence score.
- Configurable pre-check rules are persisted in SQLite. The initial local rule
  set requires a commercial invoice, packing list, and bill of lading. Case
  Review can enable/disable rules and add required-document or minimum
  insurance-to-invoice coverage rules. Rule changes apply only to future runs.
- Purchase Orders and Letters of Credit are supported document types. Their
  labelled fields are extracted with evidence; purchase-order quantities,
  currency, and values are compared with invoices, while LC currency, ports,
  applicant, and beneficiary can be compared with shipment documents.
  Explicitly labelled LC required-document clauses create critical checklist
  findings when a supported required document is absent from the active pack.
  Explicit Bill of Lading shipment dates are also checked against the LC latest
  shipment date, and internally inconsistent LC shipment/expiry windows are flagged.
- Case Review includes a submission checklist that combines active required-document
  rules and explicitly listed LC documents. It reports required, uploaded,
  validated, missing, and needs-review counts, plus a non-decision readiness state.
- The Streamlit dashboard now requires an initial organization administrator
  setup, then local sign-in. Cases are scoped to the signed-in organization and
  dashboard actions are restricted by admin, manager, preparer, reviewer, and
  auditor roles. This is a local deployment foundation, not yet enterprise SSO.
- Messaging: channel-independent message/response contracts, Telegram private
  chat routing, case linking, PDF upload acknowledgements, and status responses.
  Telegram transport requires a user-provided token and has not been live-tested.
- Agent core: allow-listed tools with Pydantic input/output validation,
  per-agent tool limits and deadlines, structured results, execution timing,
  retryable timeouts, SQLite workflow/attempt history, and sequential task
  coordination with dependency metadata for later parallel execution.
- Intake can invoke document processing and report extraction findings.
  Extraction is deterministic and limited to explicit labels.
- Document Auditor checks the default export document pack (commercial invoice,
  packing list, and bill of lading) for missing documents and exact normalized
  values that conflict across documents. It reports source-linked evidence but
  does not decide whether a discrepancy is acceptable. Shipment Guardian and
  Underwriting Agent remain explicit `not_implemented` placeholders. OCR is an
  adapter protocol only, with no configured OCR implementation.
- Not included: LLM-based extraction, semantic or policy-based document checks,
  vessel/container tracking, insurance/pledge checks, parallel execution,
  lender policies, credit recommendations, approvals, or payments.
- Timeout note: timeouts bound the orchestrator's wait. Python cannot forcibly
  stop a running thread, so a timed-out handler may finish in the background;
  future external tools must also enforce their own request-level timeouts.
- A `RiskAssessment` is a data model only. Nothing here verifies evidence or
  makes a financing decision. Uploaded originals are never edited.

Logging is configured through the standard Python logger. User-facing failures
are shown in the dashboard and recorded in the application log.
# LIQUIDTRADE-AI
