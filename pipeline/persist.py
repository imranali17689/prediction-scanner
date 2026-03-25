"""
Persist phase: write accepted and rejected opportunity records to JSONL via JsonlOpportunitySink.
"""
from sinks.jsonl_sink import JsonlOpportunitySink


def persist_opportunities(
    sink: JsonlOpportunitySink,
    accepted_records: list[dict],
    rejected_records: list[dict],
) -> None:
    """Append accepted_records to accepted JSONL and rejected_records to rejected JSONL. Fail-fast on OSError."""
    for record in accepted_records:
        sink.append_accepted(record)
    for record in rejected_records:
        sink.append_rejected(record)
