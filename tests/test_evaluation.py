import json

import pytest

from liquidtrade.evaluation.metrics import (
    discrepancy_identity,
    discrepancy_metrics,
    exact_match_rate,
    precision_recall,
    shipment_chronology_metrics,
)
from liquidtrade.evaluation.models import (
    AnnotationStatus,
    BenchmarkCase,
    BenchmarkDocument,
    DatasetSource,
    GroundTruthDiscrepancy,
    GroundTruthField,
    GroundTruthShipmentEvent,
)
from liquidtrade.evaluation.runner import BenchmarkRunner


def benchmark_case(**updates) -> BenchmarkCase:
    values = {
        "benchmark_id": "bench-1",
        "package_id": "pkg-1",
        "dataset_source": DatasetSource.SYNTHETIC,
        "documents": [
            BenchmarkDocument(
                document_id="doc-1",
                document_type="commercial_invoice",
                filename="invoice.pdf",
                pdf_text=(
                    "COMMERCIAL INVOICE\nInvoice No: INV-1\n"
                    "Invoice Date: 2026-12-01\nExporter: Example Exporter\n"
                    "Importer: Example Buyer\nCurrency: USD\n"
                    "Total Amount: USD 100.00"
                ),
                ground_truth_fields=[
                    GroundTruthField(
                        field_name="document_number",
                        correct_value="INV-1",
                        normalized_value="INV-1",
                        source_document_id="doc-1",
                        page_number=1,
                        evidence_text="Invoice No: INV-1",
                    )
                ],
            )
        ],
        "expected_discrepancies": [],
        "expected_shipment_events": [],
        "expected_review_outcome": "REVIEW_REQUIRED",
        "annotation_status": AnnotationStatus.HUMAN_VERIFIED,
        "ground_truth_reviewer_reference": "reviewer-test",
    }
    values.update(updates)
    return BenchmarkCase.model_validate(values)


def test_precision_recall_correct_and_incorrect_values() -> None:
    tp, fp, fn, precision, recall, f1 = precision_recall(
        {"invoice_number=INV-1", "currency=USD"},
        {"invoice_number=INV-1", "currency=EUR", "extra=unsupported"},
    )
    assert tp == 1
    assert fp == 2
    assert fn == 1
    assert 0 < precision < 1
    assert 0 < recall < 1
    assert 0 < f1 < 1


def test_missing_and_extra_field_metrics() -> None:
    tp, fp, fn, precision, recall, f1 = precision_recall(
        {"currency=USD", "total=100"},
        {"currency=USD", "unsupported=X"},
    )
    assert tp == 1
    assert fp == 1
    assert fn == 1
    assert 0 < precision < 1
    assert recall == 0.5


def test_exact_match_and_empty_inputs() -> None:
    assert exact_match_rate(["A", "B"], ["A", "B"]) == 1.0
    assert exact_match_rate(["A"], ["X"]) == 0.0
    assert exact_match_rate([], []) is None
    assert exact_match_rate(["A"], []) == 0.0
    tp, fp, fn, precision, recall, f1 = precision_recall([], [])
    assert (tp, fp, fn, precision, recall, f1) == (0, 0, 0, 0.0, 0.0, 0.0)


def test_discrepancy_correct_missed_and_false_positive() -> None:
    metrics = discrepancy_metrics(
        {"arithmetic_mismatch", "missing_document"},
        {"arithmetic_mismatch", "unsupported_finding"},
    )
    assert metrics["true_positives"] == 1
    assert metrics["false_positive_count"] == 1
    assert metrics["missed_discrepancy_count"] == 1


def test_conflicting_ground_truth_is_represented() -> None:
    field = GroundTruthField(
        field_name="vessel_arrival",
        correct_value=None,
        normalized_value=None,
        source_document_id="doc-1",
        ambiguous=True,
        conflicting=True,
        evidence_text="ETA 2026-10-01 and actual 2026-10-20",
    )
    assert field.ambiguous
    assert field.conflicting
    assert field.correct_value is None


def test_shipment_chronology_metrics() -> None:
    metrics = shipment_chronology_metrics(
        {"vessel_departure=2026-10-01=confirmed_documentary"},
        {"vessel_departure=2026-10-01=estimated"},
    )
    assert metrics["true_positives"] == 0
    assert metrics["false_positive_count"] == 1
    assert metrics["missed_event_count"] == 1


def test_runner_repeatability(tmp_path) -> None:
    benchmark = benchmark_case()
    database_a = tmp_path / "a.db"
    database_b = tmp_path / "b.db"
    runner_a = BenchmarkRunner(database_a, tmp_path / "uploads-a")
    runner_b = BenchmarkRunner(database_b, tmp_path / "uploads-b")

    result_a = runner_a.run_case(benchmark)
    result_b = runner_b.run_case(benchmark)

    assert result_a["benchmark_id"] == benchmark.benchmark_id
    assert result_b["benchmark_id"] == benchmark.benchmark_id
    assert result_a["extraction"] == result_b["extraction"]
    assert result_a["discrepancies"] == result_b["discrepancies"]
    assert result_a["shipment"] == result_b["shipment"]
    assert result_a["review"]["expected_outcome"] == (
        benchmark.expected_review_outcome
    )


def test_empty_benchmark_runner(tmp_path) -> None:
    benchmark = benchmark_case(documents=[], expected_review_outcome="INSUFFICIENT_INFORMATION")
    result = BenchmarkRunner(
        tmp_path / "empty.db",
        tmp_path / "empty-uploads",
    ).run_case(benchmark)
    assert result["workflow_status"] == "failed"
    assert "unsupported" not in result
    assert result["extraction"]["precision"] == 0.0


def test_unsupported_document_is_reported(tmp_path) -> None:
    benchmark = benchmark_case(
        documents=[
            BenchmarkDocument(
                document_id="doc-x",
                document_type="unknown_document",
                filename="unknown.pdf",
                pdf_text="unknown",
            )
        ]
    )
    result = BenchmarkRunner(
        tmp_path / "unsupported.db",
        tmp_path / "unsupported-uploads",
    ).run_case(benchmark)
    assert result["unsupported_documents"] == ["doc-x"]
    assert result["workflow_status"] == "failed"


def test_json_and_csv_output(tmp_path) -> None:
    benchmark = benchmark_case()
    runner = BenchmarkRunner(
        tmp_path / "output.db",
        tmp_path / "output-uploads",
    )
    result = runner.run_case(benchmark)
    json_path = tmp_path / "results.json"
    csv_path = tmp_path / "results.csv"
    runner.write_json([result], json_path)
    runner.write_csv([result], csv_path)
    assert json.loads(json_path.read_text(encoding="utf-8"))[0]["benchmark_id"] == "bench-1"
    assert "benchmark_id" in csv_path.read_text(encoding="utf-8")


def test_empty_exact_match_is_unavailable() -> None:
    from liquidtrade.evaluation.metrics import exact_match_rate

    assert exact_match_rate([], []) is None
    assert exact_match_rate(["A"], []) == 0.0
    assert exact_match_rate([], ["A"]) == 0.0


def test_duplicate_discrepancy_identities_preserve_multiplicity() -> None:
    metrics = discrepancy_metrics(
        {
            "pkg::arithmetic_mismatch::0",
            "pkg::arithmetic_mismatch::1",
        },
        {
            "pkg::arithmetic_mismatch::0",
        },
    )
    assert metrics["true_positives"] == 1
    assert metrics["missed_discrepancy_count"] == 1


def test_two_documents_keep_field_values_separate(tmp_path) -> None:
    benchmark = benchmark_case(
        benchmark_id="two-values",
        documents=[
            BenchmarkDocument(
                document_id="doc-a",
                document_type="commercial_invoice",
                filename="a.pdf",
                pdf_text=(
                    "COMMERCIAL INVOICE\nInvoice No: A\n"
                    "Invoice Date: 2026-12-01\nExporter: E\n"
                    "Importer: B\nCurrency: USD\nTotal Amount: USD 100"
                ),
                ground_truth_fields=[
                    GroundTruthField(
                        field_name="total_value",
                        normalized_value="100",
                        source_document_id="doc-a",
                    )
                ],
            ),
            BenchmarkDocument(
                document_id="doc-b",
                document_type="commercial_invoice",
                filename="b.pdf",
                pdf_text=(
                    "COMMERCIAL INVOICE\nInvoice No: B\n"
                    "Invoice Date: 2026-12-01\nExporter: E\n"
                    "Importer: B\nCurrency: USD\nTotal Amount: USD 200"
                ),
                ground_truth_fields=[
                    GroundTruthField(
                        field_name="total_value",
                        normalized_value="200",
                        source_document_id="doc-b",
                    )
                ],
            ),
        ],
    )
    result = BenchmarkRunner(
        tmp_path / "two.db",
        tmp_path / "two-uploads",
    ).run_case(benchmark)
    assert "doc-a" in result["per_document"]
    assert "doc-b" in result["per_document"]
    assert result["per_document"]["doc-a"]["actual_source_document_id"]
    assert result["per_document"]["doc-b"]["actual_source_document_id"]


def test_completed_workflow_without_extractions_is_ineligible(tmp_path) -> None:
    benchmark = benchmark_case(
        documents=[
            BenchmarkDocument(
                document_id="unknown",
                document_type="commercial_invoice",
                filename="unknown.pdf",
                pdf_text="GENERAL DOCUMENT",
            )
        ]
    )
    result = BenchmarkRunner(
        tmp_path / "no-extractions.db",
        tmp_path / "no-extractions-uploads",
    ).run_case(benchmark)
    assert result["evaluation_status"] == "skipped"
    assert result["summary"]["evaluation_eligible"] is False
    assert result["extraction"]["exact_match_rate"] is None


def test_ambiguous_only_ground_truth_counts_exclusions(tmp_path) -> None:
    benchmark = benchmark_case(
        documents=[
            BenchmarkDocument(
                document_id="doc-a",
                document_type="commercial_invoice",
                filename="ambiguous.pdf",
                pdf_text="COMMERCIAL INVOICE",
                ground_truth_fields=[
                    GroundTruthField(
                        field_name="total_value",
                        normalized_value=None,
                        source_document_id="doc-a",
                        ambiguous=True,
                    )
                ],
            )
        ]
    )
    result = BenchmarkRunner(
        tmp_path / "ambiguous.db",
        tmp_path / "ambiguous-uploads",
    ).run_case(benchmark)
    assert result["summary"]["ambiguous_annotation_count"] == 1
    assert result["summary"]["eligible_annotation_count"] == 0


def test_repeat_execution_against_same_database_is_repeatable(tmp_path) -> None:
    benchmark = benchmark_case()
    database = tmp_path / "repeat.db"
    runner = BenchmarkRunner(database, tmp_path / "repeat-uploads")
    first = runner.run_case(benchmark)
    second = runner.run_case(benchmark)
    assert first["extraction"] == second["extraction"]
    assert first["discrepancies"] == second["discrepancies"]


def test_semantic_discrepancy_with_different_database_ids_matches() -> None:
    ground_truth = discrepancy_identity(
        "pkg-1",
        "invoice_arithmetic",
        ["doc-a"],
    )
    predicted = discrepancy_identity(
        "pkg-1",
        "invoice_arithmetic",
        ["actual-doc-a"],
    )
    ground_truth = ground_truth.replace("doc-a", "actual-doc-a")
    assert ground_truth == predicted


def test_unannotated_predicted_field_is_not_false_positive() -> None:
    ground_truth_field = [
        "doc-a::document_number=INV-1",
    ]
    predicted_field = [
        "doc-a::document_number=INV-1",
        "doc-a::currency=USD",
    ]
    expected_annotated = set(ground_truth_field)
    predicted_annotated = set(
        item for item in predicted_field
        if item.split("::", 1)[1].split("=", 1)[0] == "document_number"
    )
    metrics = precision_recall(expected_annotated, predicted_annotated)
    assert metrics[1] == 0
    assert metrics[2] == 0


def test_shipment_estimated_does_not_match_confirmed() -> None:
    metrics = shipment_chronology_metrics(
        {
            "pkg::d1::vessel_arrival::2026-10-01::estimated"
        },
        {
            "pkg::d1::vessel_arrival::2026-10-01::confirmed_documentary"
        },
    )
    assert metrics["true_positives"] == 0
    assert metrics["false_positive_count"] == 1
    assert metrics["missed_event_count"] == 1


def test_ambiguous_only_exact_match_is_unavailable() -> None:
    assert exact_match_rate([], []) is None
    assert exact_match_rate([], ["doc-a::total_value=100"]) == 0.0


def test_document_isolation_preserves_duplicate_field_names() -> None:
    result = precision_recall(
        {
            "doc-a::total_value=100",
            "doc-b::total_value=200",
        },
        {
            "doc-a::total_value=100",
        },
    )
    assert result[0:3] == (1, 0, 1)
