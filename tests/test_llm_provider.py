import sys
from types import ModuleType, SimpleNamespace

from pydantic import ValidationError

from liquidtrade.services.llm_provider import (
    ExtractionEnvelope,
    GeminiProvider,
    MissingKeyProvider,
    create_llm_provider,
)


def test_missing_api_key_uses_explicit_demo_mode() -> None:
    provider = create_llm_provider(
        llm_provider="gemini",
        gemini_api_key=None,
        gemini_model="gemini-2.5-flash",
    )
    assert isinstance(provider, MissingKeyProvider)


def test_gemini_provider_requires_key_and_model() -> None:
    try:
        GeminiProvider("", "gemini-2.5-flash")
    except ValueError as exc:
        assert "API key" in str(exc)
    else:
        raise AssertionError("Expected GeminiProvider to reject a missing key")

    try:
        GeminiProvider("test-key", "")
    except ValueError as exc:
        assert "model" in str(exc)
    else:
        raise AssertionError("Expected GeminiProvider to reject a missing model")


def test_extraction_envelope_rejects_malformed_model_output() -> None:
    try:
        ExtractionEnvelope.model_validate_json(
            '{"document_type":"commercial_invoice","fields":[{"field_name":"invoice_number","value":"INV-1","source_page":"not-a-page"}]}'
        )
    except ValidationError:
        pass
    else:
        raise AssertionError("Expected malformed evidence to fail Pydantic validation")


def test_gemini_provider_accepts_mocked_structured_response(monkeypatch) -> None:
    google_module = ModuleType("google")
    genai_module = ModuleType("google.genai")

    class FakeHttpOptions:
        def __init__(self, timeout: int) -> None:
            self.timeout = timeout

    class FakeGenerateContentConfig:
        def __init__(self, **kwargs) -> None:
            self.kwargs = kwargs

    genai_module.types = SimpleNamespace(
        HttpOptions=FakeHttpOptions,
        GenerateContentConfig=FakeGenerateContentConfig,
    )
    google_module.genai = genai_module

    class FakeModels:
        def generate_content(self, **kwargs):
            assert kwargs["model"] == "gemini-test"
            assert kwargs["config"].kwargs["response_mime_type"] == "application/json"
            return SimpleNamespace(
                text='{"document_type":"commercial_invoice","fields":[{"field_name":"document_number","value":"INV-1","source_page":1,"source_text":"Invoice No: INV-1","ambiguous":false}],"ambiguous_fields":[]}'
            )

    class FakeClient:
        def __init__(self, **kwargs) -> None:
            self.models = FakeModels()

    genai_module.Client = FakeClient
    monkeypatch.setitem(sys.modules, "google", google_module)
    monkeypatch.setitem(sys.modules, "google.genai", genai_module)

    provider = GeminiProvider("test-key", "gemini-test", max_retries=0)
    envelope = provider.generate_extraction(
        "COMMERCIAL INVOICE\nInvoice No: INV-1",
        "commercial_invoice",
        1,
        5,
    )

    assert envelope.document_type == "commercial_invoice"
    assert envelope.fields[0].field_name == "document_number"
    assert envelope.fields[0].value == "INV-1"
