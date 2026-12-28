"""Repeatable benchmark runner using existing workflow-scoped outputs."""

import csv
import json
from pathlib import Path
from typing import Iterable

import pymupdf

from liquidtrade.database.db import Database
from liquidtrade.evaluation.metrics import (
    discrepancy_metrics,
    exact_match_rate,
    precision_recall,
    review_duration_metrics,
    safe_ratio,
    shipment_chronology_metrics,
    discrepancy_identity,
    shipment_event_identity,
)
from liquidtrade.evaluation.models import BenchmarkCase
from liquidtrade.orchestrator.workflow import WorkflowOrchestrator
from liquidtrade.services.document_storage import DocumentStorage


def generate_pdf(text: str) -> bytes:
    pdf = pymupdf.open()
    page = pdf.new_page()
    page.insert_textbox(pymupdf.Rect(40, 40, 550, 750), text, fontsize=11)
    content = pdf.tobytes()
    pdf.close()
    return content


def load_benchmark(path: str | Path) -> BenchmarkCase:
    return BenchmarkCase.model_validate_json(Path(path).read_text(encoding="utf-8"))


class BenchmarkRunner:
    def __init__(
        self,
        database_path: str | Path,
        upload_dir: str | Path,
    ) -> None:
        self.database_path = Path(database_path)
        self.upload_dir = Path(upload_dir)

    def run_case(self, benchmark: BenchmarkCase) -> dict:
        workflow = WorkflowOrchestrator(
            Database(self.database_path),
            DocumentStorage(self.upload_dir, 50 * 1024 * 1024),
        )
        workflow.initialize()
        case = workflow.create_case(
            exporter_name="Benchmark Exporter",
            buyer_name="Benchmark Buyer",
        )

        document_ids: list[str] = []
        benchmark_document_to_actual_id: dict[str, str] = {}
        unsupported_documents: list[str] = []
        try:
            for benchmark_document in benchmark.documents:
                if benchmark_document.document_type.lower() not in {
                    "commercial_invoice",
                    "packing_list",
                    "bill_of_lading",
                    "supporting_shipment",
                }:
                    unsupported_documents.append(benchmark_document.document_id)
                    continue
                if benchmark_document.pdf_text is not None:
                    content = generate_pdf(benchmark_document.pdf_text)
                elif benchmark_document.content_path is not None:
                    content = Path(benchmark_document.content_path).read_bytes()
                else:
                    unsupported_documents.append(benchmark_document.document_id)
                    continue
                document = workflow.register_document(
                    case.case_id,
                    benchmark_document.filename,
                    content,
                )
                document_ids.append(document.document_id)
                benchmark_document_to_actual_id[
                    benchmark_document.document_id
                ] = document.document_id
        except Exception as exc:
            return self._failed_result(
                benchmark,
                case.case_id,
                None,
                f"Document registration failed: {exc}",
            )

        if not document_ids:
            return self._failed_result(
                benchmark,
                case.case_id,
                None,
                "No supported benchmark documents were registered",
                unsupported_documents,
            )

        try:
            execution = workflow.run_foundation_workflow(
                case.case_id,
                document_ids,
            )
        except Exception as exc:
            return self._failed_result(
                benchmark,
                case.case_id,
                None,
                f"Workflow failed: {exc}",
                unsupported_documents,
            )

        if execution.status.value not in {"completed"}:
            return self._ineligible_result(
                benchmark,
                case.case_id,
                execution.workflow_id,
                execution.status.value,
                "Workflow is partial or failed",
                unsupported_documents,
            )

        extractions = workflow.database.list_workflow_document_extractions(
            execution.workflow_id,
            case.case_id,
        )
        if not extractions:
            return self._ineligible_result(
                benchmark,
                case.case_id,
                execution.workflow_id,
                execution.status.value,
                "Completed workflow has no usable extraction results",
                unsupported_documents,
            )
        if not any(
            extraction.structured_document is not None
            for extraction in extractions
        ):
            return self._ineligible_result(
                benchmark,
                case.case_id,
                execution.workflow_id,
                execution.status.value,
                "Completed workflow has no usable structured extraction results",
                unsupported_documents,
            )
        agent_records = [
            record for record in workflow.list_agent_executions(case.case_id)
            if record.workflow_id == execution.workflow_id
        ]
        outputs = {
            record.agent_name: record.output
            for record in agent_records
            if record.output is not None
        }
        eligible_annotations = [
            annotation
            for document in benchmark.documents
            for annotation in document.ground_truth_fields
            if not annotation.ambiguous
            and not annotation.conflicting
            and annotation.normalized_value is not None
        ]
        ambiguous_annotations = [
            annotation
            for document in benchmark.documents
            for annotation in document.ground_truth_fields
            if annotation.ambiguous
        ]
        conflicting_annotations = [
            annotation
            for document in benchmark.documents
            for annotation in document.ground_truth_fields
            if annotation.conflicting
        ]

        predicted_field_items: list[str] = []
        per_field: dict[str, dict] = {}
        per_document: dict[str, dict] = {}
        per_document_type: dict[str, dict] = {}
        type_counts: dict[str, dict[str, int]] = {}
        per_field_expected: dict[str, list[str]] = {}
        per_field_predicted: dict[str, list[str]] = {}
        for benchmark_document in benchmark.documents:
            actual_document_id = benchmark_document_to_actual_id.get(
                benchmark_document.document_id
            )
            document_extraction = next(
                (
                    extraction for extraction in extractions
                    if actual_document_id is not None
                    and extraction.source_document_id == actual_document_id
                ),
                None,
            )
            predicted_by_field = {
                evidence.field_name: evidence.normalized_value
                for evidence in (
                    document_extraction.evidence_fields
                    if document_extraction is not None
                    else []
                )
                if evidence.normalized_value is not None
            }
            expected_annotations = [
                annotation
                for annotation in benchmark_document.ground_truth_fields
                if not annotation.ambiguous
                and not annotation.conflicting
                and annotation.normalized_value is not None
            ]
            expected_items = [
                (
                    f"{benchmark_document.document_id}"
                    f"::{annotation.field_name}"
                    f"={annotation.normalized_value}"
                )
                for annotation in expected_annotations
            ]
            predicted_items = [
                (
                    f"{benchmark_document.document_id}"
                    f"::{field_name}"
                    f"={normalized_value}"
                )
                for field_name, normalized_value in predicted_by_field.items()
                if any(
                    annotation.field_name == field_name
                    and not annotation.ambiguous
                    and not annotation.conflicting
                    and annotation.normalized_value is not None
                    for annotation in benchmark_document.ground_truth_fields
                )
            ]
            predicted_field_items.extend(predicted_items)
            tp, fp, fn, precision, recall, f1 = precision_recall(
                expected_items,
                predicted_items,
            )
            per_document[benchmark_document.document_id] = {
                "benchmark_document_id": benchmark_document.document_id,
                "actual_source_document_id": actual_document_id,
                "document_type": benchmark_document.document_type,
                "true_positive_count": tp,
                "false_positive_count": fp,
                "false_negative_count": fn,
                "precision": precision,
                "recall": recall,
                "f1": f1,
            }

            document_type = benchmark_document.document_type
            counts = type_counts.setdefault(
                document_type,
                {
                    "document_count": 0,
                    "true_positive_count": 0,
                    "false_positive_count": 0,
                    "false_negative_count": 0,
                },
            )
            counts["document_count"] += 1
            counts["true_positive_count"] += tp
            counts["false_positive_count"] += fp
            counts["false_negative_count"] += fn

            for annotation in expected_annotations:
                field_name = annotation.field_name
                identity = (
                    f"{benchmark_document.document_id}"
                    f"::{field_name}"
                    f"={annotation.normalized_value}"
                )
                per_field_expected.setdefault(field_name, []).append(identity)
                predicted_identity = (
                    f"{benchmark_document.document_id}"
                    f"::{field_name}"
                    f"={predicted_by_field.get(field_name)}"
                    if field_name in predicted_by_field
                    else None
                )
                field_tp = int(predicted_identity == identity)
                field_fp = int(
                    predicted_identity is not None
                    and predicted_identity != identity
                )
                field_fn = int(predicted_identity is None)
                field_precision = safe_ratio(field_tp, field_tp + field_fp)
                field_recall = safe_ratio(field_tp, field_tp + field_fn)
                field_f1 = (
                    safe_ratio(
                        2 * field_precision * field_recall,
                        field_precision + field_recall,
                    )
                    if field_precision + field_recall > 0
                    else 0.0
                )
                per_field.setdefault(
                    field_name,
                    {
                        "true_positive_count": 0,
                        "false_positive_count": 0,
                        "false_negative_count": 0,
                    },
                )
                per_field[field_name]["true_positive_count"] += field_tp
                per_field[field_name]["false_positive_count"] += field_fp
                per_field[field_name]["false_negative_count"] += field_fn
            for field_name, normalized_value in predicted_by_field.items():
                if any(
                    annotation.field_name == field_name
                    and not annotation.ambiguous
                    and not annotation.conflicting
                    and annotation.normalized_value is not None
                    for annotation in benchmark_document.ground_truth_fields
                ):
                    per_field_predicted.setdefault(field_name, []).append(
                        f"{benchmark_document.document_id}"
                        f"::{field_name}"
                        f"={normalized_value}"
                    )

        expected_field_items = [
            (
                f"{document.document_id}"
                f"::{annotation.field_name}"
                f"={annotation.normalized_value}"
            )
            for document in benchmark.documents
            for annotation in document.ground_truth_fields
            if not annotation.ambiguous
            and not annotation.conflicting
            and annotation.normalized_value is not None
        ]
        tp, fp, fn, precision, recall, f1 = precision_recall(
            expected_field_items,
            predicted_field_items,
        )

        for field_name in set(per_field_expected) | set(per_field_predicted):
            field_tp, field_fp, field_fn, field_precision, field_recall, field_f1 = (
                precision_recall(
                    per_field_expected.get(field_name, []),
                    per_field_predicted.get(field_name, []),
                )
            )
            counts = per_field.setdefault(
                field_name,
                {
                    "true_positive_count": 0,
                    "false_positive_count": 0,
                    "false_negative_count": 0,
                },
            )
            counts.update(
                {
                    "true_positive_count": field_tp,
                    "false_positive_count": field_fp,
                    "false_negative_count": field_fn,
                }
            )
            counts["precision"] = safe_ratio(
                counts["true_positive_count"],
                counts["true_positive_count"]
                + counts["false_positive_count"],
            )
            counts["recall"] = safe_ratio(
                counts["true_positive_count"],
                counts["true_positive_count"]
                + counts["false_negative_count"],
            )
            counts["f1"] = (
                safe_ratio(
                    2 * counts["precision"] * counts["recall"],
                    counts["precision"] + counts["recall"],
                )
                if counts["precision"] + counts["recall"] > 0
                else 0.0
            )

        per_document_type = {}
        for document_type, counts in type_counts.items():
            precision = safe_ratio(
                counts["true_positive_count"],
                counts["true_positive_count"]
                + counts["false_positive_count"],
            )
            recall = safe_ratio(
                counts["true_positive_count"],
                counts["true_positive_count"]
                + counts["false_negative_count"],
            )
            per_document_type[document_type] = {
                **counts,
                "precision": precision,
                "recall": recall,
                "f1": (
                    safe_ratio(
                        2 * precision * recall,
                        precision + recall,
                    )
                    if precision + recall > 0
                    else 0.0
                ),
            }


        auditor = outputs.get("document_auditor")
        predicted_discrepancy_ids: list[str] = []
        if auditor is not None:
            for finding in auditor.findings:
                source_ids: list[str] = []
                source = finding.get("source")
                if isinstance(source, list):
                    for item in source:
                        if isinstance(item, dict) and item.get("document_id"):
                            source_ids.append(str(item["document_id"]))
                elif isinstance(source, dict) and source.get("document_id"):
                    source_ids.append(str(source["document_id"]))
                scope = ",".join(sorted(set(source_ids)))
                predicted_discrepancy_ids.append(
                    discrepancy_identity(
                        benchmark.package_id,
                        str(finding.get("check", finding.get("type", "unknown"))),
                        [
                            benchmark_document_to_actual_id.get(
                                source_id,
                                source_id,
                            )
                            for source_id in (
                                [
                                    item.get("document_id")
                                    for item in source
                                    if isinstance(item, dict)
                                    and item.get("document_id")
                                ]
                                if isinstance(source, list)
                                else (
                                    [source.get("document_id")]
                                    if isinstance(source, dict)
                                    and source.get("document_id")
                                    else source_ids
                                )
                            )
                        ],
                    )
                )
        expected_discrepancy_ids = [
            discrepancy_identity(
                benchmark.package_id,
                discrepancy.type,
                [
                    benchmark_document_to_actual_id.get(
                        source_document_id,
                        source_document_id,
                    )
                    for source_document_id in (
                        discrepancy.scope_document_ids
                        or discrepancy.source_document_ids
                    )
                ],
            )
            for discrepancy in benchmark.expected_discrepancies
        ]

        shipment = outputs.get("shipment_guardian")
        predicted_events = []
        if shipment is not None:
            assessment = next(
                (
                    finding for finding in shipment.findings
                    if finding.get("type") == "shipment_assessment"
                ),
                None,
            )
            if assessment:
                predicted_events = [
                    shipment_event_identity(
                        benchmark.package_id,
                        event["source_document_id"],
                        event["event_type"],
                        event["event_date"],
                        event["certainty"],
                    )
                    for event in assessment.get("ordered_events", [])
                ]
        expected_events = [
            shipment_event_identity(
                benchmark.package_id,
                benchmark_document_to_actual_id.get(
                    event.source_document_id,
                    event.source_document_id,
                ),
                event.event_type,
                event.event_date or "",
                event.expected_certainty,
            )
            for event in benchmark.expected_shipment_events
        ]

        underwriting = outputs.get("underwriting")
        predicted_review_outcome = ""
        if underwriting is not None and underwriting.findings:
            predicted_review_outcome = (
                underwriting.findings[0]
                .get("dossier", {})
                .get("assessment_status", "")
            )

        result = {
            "benchmark_id": benchmark.benchmark_id,
            "package_id": benchmark.package_id,
            "workflow_id": execution.workflow_id,
            "case_id": case.case_id,
            "workflow_status": execution.status.value,
            "unsupported_documents": unsupported_documents,
            "summary": {
                "document_count": len(benchmark.documents),
                "supported_document_count": len(document_ids),
                "unsupported_document_count": len(unsupported_documents),
                "eligible_annotation_count": len(eligible_annotations),
                "ambiguous_annotation_count": len(ambiguous_annotations),
                "conflicting_annotation_count": len(conflicting_annotations),
                "evaluation_eligible": True,
                "workflow_status": execution.status.value,
                "review_exact_match": (
                    benchmark.expected_review_outcome == predicted_review_outcome
                ),
            },
            "extraction": {
                "true_positive_count": tp,
                "false_positive_count": fp,
                "false_negative_count": fn,
                "precision": precision,
                "recall": recall,
                "f1": f1,
                "exact_match_rate": exact_match_rate(
                    (
                        expected_field_items
                        if len(eligible_annotations) > 0
                        else []
                    ),
                    (
                        predicted_field_items
                        if len(eligible_annotations) > 0
                        else []
                    ),
                ),
            },
            "per_field": per_field,
            "per_document": per_document,
            "per_document_type": per_document_type,
            "discrepancies": discrepancy_metrics(
                expected_discrepancy_ids,
                predicted_discrepancy_ids,
            ),
            "shipment": shipment_chronology_metrics(
                expected_events,
                predicted_events,
            ),
            "review": {
                "expected_outcome": benchmark.expected_review_outcome,
                "predicted_outcome": predicted_review_outcome,
                "exact_match": (
                    benchmark.expected_review_outcome == predicted_review_outcome
                ),
                **review_duration_metrics(
                    benchmark.manual_review_duration_seconds,
                    benchmark.agent_assisted_review_duration_seconds,
                ),
            },
        }
        return result

    def run_cases(self, benchmarks: Iterable[BenchmarkCase]) -> list[dict]:
        return [self.run_case(benchmark) for benchmark in benchmarks]

    def write_json(self, results: Iterable[dict], path: str | Path) -> None:
        destination = Path(path)
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(
            json.dumps(list(results), indent=2),
            encoding="utf-8",
        )

    def write_csv(self, results: Iterable[dict], path: str | Path) -> None:
        destination = Path(path)
        destination.parent.mkdir(parents=True, exist_ok=True)
        rows = list(results)
        if not rows:
            fieldnames = [
                "benchmark_id",
                "package_id",
                "workflow_id",
                "case_id",
                "workflow_status",
            ]
        else:
            fieldnames = [
                "benchmark_id",
                "package_id",
                "workflow_id",
                "case_id",
                "workflow_status",
                "supported_document_count",
                "unsupported_document_count",
                "per_document_json",
                "per_field_json",
                "per_document_type_json",
                "extraction_precision",
                "extraction_recall",
                "extraction_exact_match_rate",
                "discrepancy_precision",
                "discrepancy_recall",
                "shipment_precision",
                "shipment_recall",
                "expected_review_outcome",
                "predicted_review_outcome",
                "review_exact_match",
            ]
        with destination.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=fieldnames)
            writer.writeheader()
            for row in rows:
                writer.writerow({
                    "benchmark_id": row["benchmark_id"],
                    "package_id": row["package_id"],
                    "workflow_id": row["workflow_id"],
                    "case_id": row["case_id"],
                    "workflow_status": row["workflow_status"],
                    "supported_document_count": row.get("summary", {}).get(
                        "supported_document_count",
                        0,
                    ),
                    "unsupported_document_count": row.get("summary", {}).get(
                        "unsupported_document_count",
                        0,
                    ),
                    "per_document_json": json.dumps(
                        row.get("per_document", {}),
                        sort_keys=True,
                    ),
                    "per_field_json": json.dumps(
                        row.get("per_field", {}),
                        sort_keys=True,
                    ),
                    "per_document_type_json": json.dumps(
                        row.get("per_document_type", {}),
                        sort_keys=True,
                    ),
                    "extraction_precision": row.get("extraction", {}).get(
                        "precision",
                        0.0,
                    ),
                    "extraction_recall": row.get("extraction", {}).get(
                        "recall",
                        0.0,
                    ),
                    "extraction_exact_match_rate": row.get(
                        "extraction",
                        {},
                            ).get("exact_match_rate", None),
                    "discrepancy_precision": row.get(
                        "discrepancies",
                        {},
                    ).get("precision", 0.0),
                    "discrepancy_recall": row.get(
                        "discrepancies",
                        {},
                    ).get("recall", 0.0),
                    "shipment_precision": row.get("shipment", {}).get(
                        "precision",
                        0.0,
                    ),
                    "shipment_recall": row.get("shipment", {}).get(
                        "recall",
                        0.0,
                    ),
                    "expected_review_outcome": row.get("review", {}).get(
                        "expected_outcome",
                        "",
                    ),
                    "predicted_review_outcome": row.get("review", {}).get(
                        "predicted_outcome",
                        "",
                    ),
                    "review_exact_match": row.get("review", {}).get(
                        "exact_match",
                        False,
                    ),
                })

    @staticmethod
    def _ineligible_result(
        benchmark: BenchmarkCase,
        case_id: str,
        workflow_id: str,
        workflow_status: str,
        reason: str,
        unsupported_documents: list[str] | None = None,
    ) -> dict:
        return {
            "benchmark_id": benchmark.benchmark_id,
            "package_id": benchmark.package_id,
            "workflow_id": workflow_id,
            "case_id": case_id,
            "workflow_status": workflow_status,
            "unsupported_documents": unsupported_documents or [],
            "evaluation_status": "skipped",
            "evaluation_reason": reason,
            "summary": {
                "document_count": len(benchmark.documents),
                "supported_document_count": len(benchmark.documents) - len(unsupported_documents or []),
                "unsupported_document_count": len(unsupported_documents or []),
                "eligible_annotation_count": sum(
                    1
                    for document in benchmark.documents
                    for annotation in document.ground_truth_fields
                    if not annotation.ambiguous
                    and not annotation.conflicting
                    and annotation.normalized_value is not None
                ),
                "ambiguous_annotation_count": sum(
                    1
                    for document in benchmark.documents
                    for annotation in document.ground_truth_fields
                    if annotation.ambiguous
                ),
                "conflicting_annotation_count": sum(
                    1
                    for document in benchmark.documents
                    for annotation in document.ground_truth_fields
                    if annotation.conflicting
                ),
                "workflow_status": workflow_status,
                "evaluation_eligible": False,
            },
            "extraction": {
                "true_positive_count": None,
                "false_positive_count": None,
                "false_negative_count": None,
                "precision": None,
                "recall": None,
                "f1": None,
                "exact_match_rate": None,
            },
            "per_document": {},
            "per_field": {},
            "per_document_type": {},
            "discrepancies": {
                "true_positives": None,
                "false_positive_count": None,
                "missed_discrepancy_count": None,
                "precision": None,
                "recall": None,
                "f1": None,
            },
            "shipment": {
                "true_positive_count": None,
                "false_positive_count": None,
                "missed_event_count": None,
                "precision": None,
                "recall": None,
                "f1": None,
            },
            "review": {
                "expected_outcome": benchmark.expected_review_outcome,
                "predicted_outcome": None,
                "exact_match": None,
                **review_duration_metrics(
                    benchmark.manual_review_duration_seconds,
                    benchmark.agent_assisted_review_duration_seconds,
                ),
            },
        }

    @staticmethod
    def _failed_result(
        benchmark: BenchmarkCase,
        case_id: str,
        workflow_id: str | None,
        error: str,
        unsupported_documents: list[str] | None = None,
    ) -> dict:
        return {
            "benchmark_id": benchmark.benchmark_id,
            "package_id": benchmark.package_id,
            "workflow_id": workflow_id,
            "case_id": case_id,
            "workflow_status": "failed",
            "unsupported_documents": unsupported_documents or [],
            "error": error,
            "summary": {
                "document_count": len(benchmark.documents),
                "supported_document_count": 0,
                "unsupported_document_count": len(unsupported_documents or []),
                "workflow_status": "failed",
                "evaluation_eligible": False,
                "review_exact_match": False,
            },
            "extraction": {
                "true_positive_count": 0,
                "false_positive_count": 0,
                "false_negative_count": 0,
                "precision": 0.0,
                "recall": 0.0,
                "f1": 0.0,
                "exact_match_rate": 0.0,
            },
            "discrepancies": {
                "true_positives": 0,
                "false_positive_count": 0,
                "missed_discrepancy_count": 0,
                "precision": 0.0,
                "recall": 0.0,
                "f1": 0.0,
            },
            "shipment": {
                "true_positive_count": 0,
                "false_positive_count": 0,
                "missed_event_count": 0,
                "precision": 0.0,
                "recall": 0.0,
                "f1": 0.0,
            },
            "review": {
                "expected_outcome": benchmark.expected_review_outcome,
                "predicted_outcome": "",
                "exact_match": False,
                **review_duration_metrics(
                    benchmark.manual_review_duration_seconds,
                    benchmark.agent_assisted_review_duration_seconds,
                ),
            },
        }
