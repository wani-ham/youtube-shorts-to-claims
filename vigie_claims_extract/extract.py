"""Run claim extraction on one record: segment, three LLM steps, checks in code."""

from pathlib import Path

from . import __version__
from .llm import ExtractionError, StructuredLLM
from .load import load_record
from .models import ClaimSet, LoadedRecord, SourceRef, UnitLabel
from .prompts import (
    DECOMPOSE_SYSTEM, IMPLICIT_SYSTEM, SELECT_SYSTEM, DecompositionResult, ImplicitResult,
    SelectionResult, decompose_user, record_block,
)
from .segment import segment
from .validate import check_explicit, check_implicit, finalise

SELECTED = ("factual_claim", "mixed")


def branding_of(record: LoadedRecord) -> list[str]:
    return [i.text for i in record.items
            if i.kind == "on_screen" and i.subkind in ("logo", "watermark")]


def extract(
    record: LoadedRecord,
    llm: StructuredLLM | None,
    *,
    implicit: bool = True,
    max_claims: int = 10,
) -> ClaimSet:
    """Extract claims. With llm=None, only segmentation runs (a dry run)."""
    units, dropped = segment(record)
    branding = list(dict.fromkeys(branding_of(record)))
    result = ClaimSet(
        extractor_version=__version__, media_id=record.header.media_id,
        source_url=record.header.source_url, source=SourceRef.from_header(record.header),
        input_format=record.input_format,
        model=llm.model if llm else None, units=units, dropped_text=dropped,
    )
    if llm is None or not units:
        return result

    block = record_block(record.header, branding, units)
    try:
        selection = llm.parse(SELECT_SYSTEM, block, SelectionResult, effort="low")
    except ExtractionError as exc:
        result.errors.append(f"select: {exc.code}: {exc.message}")
        return result

    known = {u.unit_id for u in units}
    labels: dict[str, UnitLabel] = {}
    for label in selection.labels:
        if label.unit_id in known and label.unit_id not in labels:
            labels[label.unit_id] = label
    missing = [u.unit_id for u in units if u.unit_id not in labels]
    if missing:
        result.errors.append("select: no label for " + ", ".join(missing))
    result.unit_labels = [labels[u.unit_id] for u in units if u.unit_id in labels]

    claims, rejected = [], []
    targets = [u for u in units if u.unit_id in labels and labels[u.unit_id].label in SELECTED]
    if targets:
        try:
            drafts = llm.parse(DECOMPOSE_SYSTEM, decompose_user(block, targets, labels),
                               DecompositionResult, effort="medium")
            found, bad = check_explicit(drafts.claims, units, record.header, branding)
            claims += found
            rejected += bad
        except ExtractionError as exc:
            result.errors.append(f"decompose: {exc.code}: {exc.message}")

    if implicit:
        try:
            drafts = llm.parse(IMPLICIT_SYSTEM, block, ImplicitResult, effort="medium")
            found, bad = check_implicit(drafts.claims, units, record.header, branding)
            claims += found
            rejected += bad
        except ExtractionError as exc:
            result.errors.append(f"implicit: {exc.code}: {exc.message}")

    result.claims, overflow = finalise(claims, max_claims, record.header.media_id)
    if result.claims and not record.header.media_id:
        result.errors.append("record has no media_id: claims can't be linked across videos")
    result.rejected = rejected + overflow
    return result


def extract_file(path: str | Path, llm: StructuredLLM | None, **options) -> ClaimSet:
    return extract(load_record(path), llm, **options)
