
"""Provider-independent LLM interface with Groq and Gemini implementations."""

from __future__ import annotations

import json
import logging
import time
from typing import Protocol

from pydantic import BaseModel, ConfigDict, Field

logger = logging.getLogger(__name__)


class LLMProviderError(RuntimeError):
    """Base error for cloud-model extraction."""


class LLMTimeoutError(LLMProviderError):
    pass


class LLMRateLimitError(LLMProviderError):
    pass


class LLMResponseError(LLMProviderError):
    pass


class EvidenceValue(BaseModel):
    model_config = ConfigDict(extra="forbid")

    field_name: str
    value: str | None = None
    source_page: int | None = Field(default=None, ge=1)
    source_text: str | None = None
    ambiguous: bool = False


class ExtractionEnvelope(BaseModel):
    model_config = ConfigDict(extra="forbid")

    document_type: str
    fields: list[EvidenceValue] = Field(default_factory=list)
    ambiguous_fields: list[str] = Field(default_factory=list)


class LLMProvider(Protocol):
    name: str

    def generate_extraction(
        self,
        document_text: str,
        document_type_hint: str,
        page_count: int,
        timeout_seconds: float,
    ) -> ExtractionEnvelope: ...


class MissingKeyProvider:
    """Provider used when cloud credentials are unavailable."""

    name = "deterministic-demo"

    def generate_extraction(
        self,
        document_text: str,
        document_type_hint: str,
        page_count: int,
        timeout_seconds: float,
    ) -> ExtractionEnvelope:
        raise LLMProviderError(
            "No configured cloud LLM provider is available; "
            "deterministic/demo extraction is active."
        )


def _groq_response_schema() -> dict:
    """Inline strict schema. Deliberately contains no $defs or $ref."""

    return {
        "type": "object",
        "properties": {
            "document_type": {"type": "string"},
            "fields": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "field_name": {"type": "string"},
                        "value": {"type": ["string", "null"]},
                        "source_page": {"type": ["integer", "null"]},
                        "source_text": {"type": ["string", "null"]},
                        "ambiguous": {"type": "boolean"},
                    },
                    "required": [
                        "field_name",
                        "value",
                        "source_page",
                        "source_text",
                        "ambiguous",
                    ],
                    "additionalProperties": False,
                },
            },
            "ambiguous_fields": {
                "type": "array",
                "items": {"type": "string"},
            },
        },
        "required": [
            "document_type",
            "fields",
            "ambiguous_fields",
        ],
        "additionalProperties": False,
    }


def _build_extraction_prompt(
    document_text: str,
    document_type_hint: str,
    page_count: int,
) -> str:
    return (
        "Extract only values explicitly printed in the supplied trade document. "
        "Never infer absent values, calculate financial totals, or fabricate "
        "page numbers or quotations. Use null for absent or unreadable values. "
        "Mark ambiguous fields for human review. Preserve original text in "
        "source_text. Use source_page only when supported by the document.\n\n"
        f"Document type hint: {document_type_hint}\n"
        f"Page count: {page_count}\n\n"
        "Return every extracted field as an object containing:\n"
        "- field_name: normalized field identifier\n"
        "- value: extracted value as text, or null\n"
        "- source_page: page number, or null\n"
        "- source_text: supporting text, or null\n"
        "- ambiguous: true when uncertain, otherwise false\n\n"
        "Supported fields include invoice number/date, exporter, importer, "
        "addresses, currency, payment terms, incoterms, countries, goods, "
        "HS code, quantity, unit, unit price, line amount, subtotal, tax, "
        "freight, insurance, grand total, ports, packing-list details, "
        "and bill-of-lading details.\n\n"
        "Do not invent missing values. Do not calculate totals. "
        "Return only JSON matching the required schema.\n\n"
        f"DOCUMENT TEXT:\n{document_text}"
    )


def _is_rate_limit(exc: Exception) -> bool:
    status = getattr(exc, "status_code", None)
    code = getattr(exc, "code", None)
    message = str(exc).lower()
    return (
        status == 429
        or code == 429
        or "429" in message
        or "rate limit" in message
        or "resource exhausted" in message
    )


def _is_timeout(exc: Exception) -> bool:
    message = str(exc).lower()
    return "timeout" in message or "timed out" in message or "deadline" in message


def _is_temporary(exc: Exception) -> bool:
    status = getattr(exc, "status_code", None)
    message = str(exc).lower()
    return (
        status in (408, 500, 502, 503, 504)
        or _is_timeout(exc)
        or "temporarily unavailable" in message
        or "service unavailable" in message
        or "high demand" in message
    )


class GroqProvider:
    """Groq implementation of the shared LLM extraction interface."""

    name = "groq"

    def __init__(
        self,
        api_key: str,
        model: str = "openai/gpt-oss-120b",
        *,
        max_retries: int = 2,
    ) -> None:
        if not api_key:
            raise ValueError("Groq API key is required")
        if not model.strip():
            raise ValueError("Groq model is required")
        if max_retries < 0:
            raise ValueError("max_retries cannot be negative")

        self.api_key = api_key
        self.model = model.strip()
        self.max_retries = max_retries

    def generate_extraction(
        self,
        document_text: str,
        document_type_hint: str,
        page_count: int,
        timeout_seconds: float,
    ) -> ExtractionEnvelope:
        try:
            from groq import Groq
        except ImportError as exc:
            raise LLMProviderError(
                "The groq dependency is not installed."
            ) from exc

        client = Groq(
            api_key=self.api_key,
            timeout=timeout_seconds,
            max_retries=0,
        )

        prompt = _build_extraction_prompt(
            document_text,
            document_type_hint,
            page_count,
        )

        schema = _groq_response_schema()

        # Guard against accidentally sending a Pydantic-generated schema.
        if "$defs" in schema or "$ref" in json.dumps(schema):
            raise RuntimeError("Groq schema must not contain $defs or $ref.")

        for attempt in range(self.max_retries + 1):
            try:
                response = client.chat.completions.create(
                    model=self.model,
                    messages=[
                        {
                            "role": "system",
                            "content": (
                                "You extract trade-document data accurately. "
                                "Return only valid JSON matching the supplied "
                                "strict JSON schema. Never fabricate evidence."
                            ),
                        },
                        {"role": "user", "content": prompt},
                    ],
                    temperature=0,
                    response_format={
                        "type": "json_schema",
                        "json_schema": {
                            "name": "trade_document_extraction",
                            "strict": True,
                            "schema": schema,
                        },
                    },
                )

                raw_text = response.choices[0].message.content

                if not raw_text:
                    raise LLMResponseError(
                        "Groq returned an empty extraction response."
                    )

                try:
                    payload = json.loads(raw_text)

                    if not isinstance(payload, dict):
                        raise ValueError("Response root must be an object.")

                    fields = payload.get("fields", [])

                    if not isinstance(fields, list):
                        raise ValueError("Fields must be a list.")

                    # Validate the exact list structure expected by the app.
                    payload["fields"] = [
                        EvidenceValue.model_validate(item)
                        for item in fields
                    ]

                    return ExtractionEnvelope.model_validate(payload)

                except (ValueError, TypeError, KeyError) as exc:
                    raise LLMResponseError(
                        "Groq returned malformed or invalid extraction data."
                    ) from exc

            except Exception as exc:
                if isinstance(exc, LLMProviderError):
                    raise

                if _is_rate_limit(exc):
                    if attempt < self.max_retries:
                        logger.warning(
                            "Groq rate limited; retrying attempt %s.",
                            attempt + 1,
                        )
                        time.sleep(min(2 ** attempt, 4))
                        continue
                    raise LLMRateLimitError(
                        "Groq rate limit or quota exhausted."
                    ) from exc

                if _is_temporary(exc):
                    if attempt < self.max_retries:
                        logger.warning(
                            "Groq temporarily unavailable; retrying attempt %s.",
                            attempt + 1,
                        )
                        time.sleep(min(2 ** attempt, 4))
                        continue

                    if _is_timeout(exc):
                        raise LLMTimeoutError(
                            "Groq document extraction timed out."
                        ) from exc

                    raise LLMResponseError(
                        "Groq service is temporarily unavailable. "
                        "Please retry shortly."
                    ) from exc

                logger.exception("Groq extraction request failed.")
                raise LLMResponseError(
                    f"Groq request failed: {exc}"
                ) from exc

        raise LLMResponseError("Groq extraction failed.")


class GeminiProvider:
    """Google Gemini implementation of the shared LLM interface."""

    name = "gemini"

    def __init__(
        self,
        api_key: str,
        model: str,
        *,
        max_retries: int = 2,
    ) -> None:
        if not api_key:
            raise ValueError("Gemini API key is required")
        if not model.strip():
            raise ValueError("Gemini model is required")
        if max_retries < 0:
            raise ValueError("max_retries cannot be negative")

        self.api_key = api_key
        self.model = model.strip()
        self.max_retries = max_retries

    def generate_extraction(
        self,
        document_text: str,
        document_type_hint: str,
        page_count: int,
        timeout_seconds: float,
    ) -> ExtractionEnvelope:
        try:
            from google import genai
            from google.genai import types
        except ImportError as exc:
            raise LLMProviderError(
                "The google-genai dependency is not installed."
            ) from exc

        client = genai.Client(
            api_key=self.api_key,
            http_options=types.HttpOptions(
                timeout=max(1, int(timeout_seconds * 1000))
            ),
        )

        prompt = _build_extraction_prompt(
            document_text,
            document_type_hint,
            page_count,
        )

        for attempt in range(self.max_retries + 1):
            try:
                response = client.models.generate_content(
                    model=self.model,
                    contents=prompt,
                    config=types.GenerateContentConfig(
                        response_mime_type="application/json",
                        response_json_schema=ExtractionEnvelope.model_json_schema(),
                        temperature=0,
                    ),
                )

                raw_text = response.text

                if not raw_text:
                    raise LLMResponseError(
                        "Gemini returned an empty extraction response."
                    )

                return ExtractionEnvelope.model_validate_json(raw_text)

            except Exception as exc:
                if isinstance(exc, LLMProviderError):
                    raise

                if _is_rate_limit(exc) or _is_temporary(exc):
                    if attempt < self.max_retries:
                        logger.warning(
                            "Gemini temporarily unavailable; retrying attempt %s.",
                            attempt + 1,
                        )
                        time.sleep(min(2 ** attempt, 4))
                        continue

                    if _is_rate_limit(exc):
                        raise LLMRateLimitError(
                            "Gemini free-tier quota or rate limit was exhausted."
                        ) from exc

                    if _is_timeout(exc):
                        raise LLMTimeoutError(
                            "Gemini document extraction timed out."
                        ) from exc

                    raise LLMResponseError(
                        "Gemini service is temporarily unavailable."
                    ) from exc

                logger.exception("Gemini extraction request failed.")
                raise LLMResponseError(
                    "Gemini returned malformed or invalid extraction data."
                ) from exc

        raise LLMResponseError("Gemini extraction failed.")


def create_llm_provider(
    *,
    llm_provider: str,
    gemini_api_key: str | None,
    gemini_model: str,
    groq_api_key: str | None = None,
    groq_model: str = "openai/gpt-oss-120b",
) -> LLMProvider:
    """Create the configured provider without silently switching providers."""

    selected = llm_provider.strip().lower()

    if selected == "groq":
        if not groq_api_key:
            logger.warning("Groq selected but its API key is missing.")
            return MissingKeyProvider()
        return GroqProvider(groq_api_key, groq_model)

    if selected == "gemini":
        if not gemini_api_key:
            logger.warning("Gemini selected but its API key is missing.")
            return MissingKeyProvider()
        return GeminiProvider(gemini_api_key, gemini_model)

    logger.warning(
        "Unsupported LLM provider %s; using deterministic/demo mode.",
        selected,
    )
    return MissingKeyProvider()
