"""Pure, zero-denominator-safe benchmark metrics."""

from collections import Counter
from typing import Iterable


def safe_ratio(numerator: int | float, denominator: int | float) -> float:
    if denominator <= 0:
        return 0.0
    return float(numerator) / float(denominator)


def precision_recall(
    expected: Iterable[str],
    predicted: Iterable[str],
) -> tuple[int, int, int, float, float, float]:
    expected_counts = Counter(expected)
    predicted_counts = Counter(predicted)
    identities = expected_counts.keys() | predicted_counts.keys()
    true_positives = sum(
        min(expected_counts[identity], predicted_counts[identity])
        for identity in identities
    )
    false_positives = sum(
        max(0, predicted_counts[identity] - expected_counts[identity])
        for identity in identities
    )
    false_negatives = sum(
        max(0, expected_counts[identity] - predicted_counts[identity])
        for identity in identities
    )
    precision = safe_ratio(true_positives, true_positives + false_positives)
    recall = safe_ratio(true_positives, true_positives + false_negatives)
    f1 = (
        safe_ratio(2 * precision * recall, precision + recall)
        if precision + recall > 0
        else 0.0
    )
    return (
        true_positives,
        false_positives,
        false_negatives,
        precision,
        recall,
        f1,
    )


def exact_match_rate(
    expected: Iterable[str],
    predicted: Iterable[str],
) -> float | None:
    expected_items = list(expected)
    predicted_items = list(predicted)
    if not expected_items:
        return None if not predicted_items else 0.0
    if not expected_items:
        return 0.0
    if len(expected_items) != len(predicted_items):
        return 0.0
    return 1.0 if expected_items == predicted_items or Counter(expected_items) == Counter(predicted_items) else 0.0


def discrepancy_metrics(
    expected_ids: Iterable[str],
    predicted_ids: Iterable[str],
) -> dict[str, float | int]:
    tp, fp, fn, precision, recall, f1 = precision_recall(
        expected_ids,
        predicted_ids,
    )
    return {
        "true_positives": tp,
        "false_positive_count": fp,
        "missed_discrepancy_count": fn,
        "precision": precision,
        "recall": recall,
        "f1": f1,
    }


def shipment_chronology_metrics(
    expected: Iterable[str],
    predicted: Iterable[str],
) -> dict[str, float | int]:
    tp, fp, fn, precision, recall, f1 = precision_recall(expected, predicted)
    return {
        "true_positives": tp,
        "false_positive_count": fp,
        "missed_event_count": fn,
        "precision": precision,
        "recall": recall,
        "f1": f1,
    }


def discrepancy_identity(
    package_id: str,
    discrepancy_type: str,
    scope_document_ids: Iterable[str],
) -> str:
    aliases = {
        "invoice_amount_mismatch": "invoice_arithmetic",
        "arithmetic_mismatch": "invoice_arithmetic",
        "missing_required_document": "required_document",
    }
    normalized_type = aliases.get(discrepancy_type, discrepancy_type)
    scope = ",".join(sorted(set(str(item) for item in scope_document_ids)))
    return f"{package_id}::{normalized_type}::{scope}"


def shipment_event_identity(
    package_id: str,
    source_document_id: str,
    event_type: str,
    event_date: str,
    certainty: str,
) -> str:
    return (
        f"{package_id}::{source_document_id}::{event_type}"
        f"::{event_date or ''}::{certainty}"
    )


def review_duration_metrics(
    manual_seconds: float | None,
    agent_seconds: float | None,
) -> dict[str, float | None]:
    if manual_seconds is None or agent_seconds is None:
        return {
            "manual_review_duration_seconds": manual_seconds,
            "agent_assisted_review_duration_seconds": agent_seconds,
            "duration_delta_seconds": None,
        }
    return {
        "manual_review_duration_seconds": manual_seconds,
        "agent_assisted_review_duration_seconds": agent_seconds,
        "duration_delta_seconds": manual_seconds - agent_seconds,
    }
