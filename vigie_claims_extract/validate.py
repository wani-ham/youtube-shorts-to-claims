"""Checks in code between the LLM steps: quotes, ids, entities, duplicates, priority."""

import re
import unicodedata

from rapidfuzz import fuzz

from .models import Claim, RecordHeader, RejectedClaim, Unit
from .prompts import DraftClaim, ImplicitDraft

QUOTE_FUZZY_RATIO = 92   # tolerate a stray space or apostrophe, not a paraphrase
DUPLICATE_RATIO = 88     # same claim stated twice (speech and post caption, for example)
ENTITY_RATIO = 85

TYPE_PRIORITY = {
    "impersonation": 6, "endorsement": 6, "financial_promise": 6, "statistic": 5,
    "statement_attribution": 4, "event": 4, "definition_or_fact": 3, "prediction": 2,
    "other": 1,
}

# Context lines an implicit claim may cite, and whether they are observed facts
# (as opposed to a model's interpretation of the frames).
CONTEXT_BASIS = {
    "logos": True, "logo": True, "watermark": True, "uploader": True, "ad sponsor": True,
    "sponsor": True, "platform": True, "posted": True, "footage type": False,
    "source footage": False, "editing": False, "visual summary": False,
}


def normalise(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).casefold()
    text = re.sub(r"[‘’´`]", "'", text)
    text = re.sub(r"[“”«»]", '"', text)
    text = re.sub(r"[‐‑‒–—]", "-", text)
    return " ".join(text.split())


def find_quote(quote: str, units: list[Unit]) -> tuple[Unit | None, bool]:
    """The unit containing the quote, and whether the match was exact."""
    needle = normalise(quote).strip(" .,'\"")
    if not needle:
        return None, False
    for unit in units:
        if needle in normalise(unit.text):
            return unit, True
    best, best_score = None, 0.0
    for unit in units:
        score = fuzz.partial_ratio(needle, normalise(unit.text))
        if score > best_score:
            best, best_score = unit, score
    if best_score >= QUOTE_FUZZY_RATIO and len(needle) >= 8:
        return best, False
    return None, False


def _known_text(units: list[Unit], header: RecordHeader, branding: list[str]) -> str:
    parts = [u.text for u in units] + branding
    parts += [header.uploader or "", header.sponsor or "", header.post_caption or ""]
    return normalise(" ".join(parts))


def entity_warnings(claim_entities, known: str) -> list[str]:
    warnings = []
    for entity in claim_entities:
        name = normalise(entity.name)
        if name and fuzz.partial_ratio(name, known) < ENTITY_RATIO:
            warnings.append(f"entity not found in the record: {entity.name}")
    return warnings


def _span(units: list[Unit]) -> tuple[float | None, float | None]:
    starts = [u.start for u in units if u.start is not None]
    ends = [u.end for u in units if u.end is not None]
    return (min(starts) if starts else None, max(ends) if ends else None)


# Text the video's maker writes, so its claimant is the uploader or sponsor whatever the
# model says. Other on-screen text can be a quote card naming someone else.
PUBLISHER_SOURCES = {"on_screen:headline", "post_caption"}


def _claimant(draft: DraftClaim, unit: Unit, header: RecordHeader) -> tuple[str, str | None]:
    """The claimant, and a note when the model's choice was replaced."""
    given = draft.claimant.strip() or "unknown"
    if unit.source not in PUBLISHER_SOURCES:
        return given, None
    publisher = header.sponsor or header.uploader or "the uploader"
    if normalise(given) == normalise(publisher):
        return publisher, None
    return publisher, f'claimant set to the publisher of the {unit.source} (model said "{given}")'


def check_explicit(
    drafts: list[DraftClaim], units: list[Unit], header: RecordHeader, branding: list[str]
) -> tuple[list[Claim], list[RejectedClaim]]:
    by_id = {u.unit_id: u for u in units}
    known = _known_text(units, header, branding)
    claims, rejected = [], []
    for draft in drafts:
        ids = [i for i in draft.unit_ids if i in by_id]
        if draft.status == "cannot_disambiguate":
            rejected.append(RejectedClaim(text=draft.text or draft.quote, unit_ids=ids,
                                          reason=f"cannot disambiguate: {draft.notes or ''}".strip()))
            continue
        if not draft.text_en.strip() or not draft.quote.strip():
            rejected.append(RejectedClaim(text=draft.text, unit_ids=ids,
                                          reason="missing claim text or quote"))
            continue
        # Look in the cited units first, then anywhere, so a wrong id is repaired.
        unit, exact = find_quote(draft.quote, [by_id[i] for i in ids])
        if unit is None:
            unit, exact = find_quote(draft.quote, units)
        if unit is None:
            rejected.append(RejectedClaim(text=draft.text, unit_ids=ids,
                                          reason=f'quote not found in the source: "{draft.quote}"'))
            continue
        if unit.unit_id not in ids:
            ids = [unit.unit_id]
        warnings = [] if exact else ["quote matched approximately"]
        warnings += entity_warnings(draft.entities, known)
        start, end = _span([by_id[i] for i in ids])
        claimant, claimant_note = _claimant(draft, unit, header)
        notes = "; ".join(x for x in [draft.notes, claimant_note] if x) or None
        claims.append(Claim(
            claim_id="", text=draft.text or draft.text_en, text_en=draft.text_en,
            language=draft.language or header.spoken_language, quote=draft.quote,
            unit_ids=ids, source=unit.source, start=start, end=end, explicit=True,
            claim_type=draft.claim_type, entities=draft.entities,
            claimant=claimant, checkable=draft.checkable,
            notes=notes, warnings=warnings,
        ))
    return claims, rejected


def _basis_kind(item: str, unit_ids: set[str]) -> str | None:
    """'unit', 'observed', 'interpreted', or None if the basis is unknown."""
    key = item.strip()
    if key in unit_ids:
        return "unit"
    lowered = key.casefold()
    for label, observed in CONTEXT_BASIS.items():
        if lowered.startswith(label):
            return "observed" if observed else "interpreted"
    return None


def check_implicit(
    drafts: list[ImplicitDraft], units: list[Unit], header: RecordHeader, branding: list[str]
) -> tuple[list[Claim], list[RejectedClaim]]:
    unit_ids = {u.unit_id for u in units}
    by_id = {u.unit_id: u for u in units}
    known = _known_text(units, header, branding)
    claims, rejected = [], []
    for draft in drafts:
        kinds = [_basis_kind(b, unit_ids) for b in draft.basis]
        cited = [b.strip() for b, k in zip(draft.basis, kinds) if k == "unit"]
        if not any(k in ("unit", "observed") for k in kinds):
            rejected.append(RejectedClaim(
                text=draft.text_en, unit_ids=cited,
                reason="implicit claim rests only on model interpretation or unknown basis"))
            continue
        warnings = entity_warnings(draft.entities, known)
        if None in kinds:
            warnings.append("some basis items were not recognised")
        start, end = _span([by_id[i] for i in cited])
        claims.append(Claim(
            claim_id="", text=draft.text, text_en=draft.text_en,
            language=draft.language or header.spoken_language, quote=None, unit_ids=cited,
            source="framing", start=start, end=end, explicit=False,
            claim_type=draft.claim_type, entities=draft.entities,
            claimant=draft.claimant or header.uploader or header.sponsor or "unknown",
            checkable=draft.checkable,
            notes="; ".join(x for x in [draft.notes, "basis: " + ", ".join(draft.basis)] if x),
            warnings=warnings,
        ))
    return claims, rejected


def score(claim: Claim) -> int:
    value = TYPE_PRIORITY.get(claim.claim_type, 0)
    if not claim.checkable:
        value -= 5
    if claim.warnings:
        value -= 1
    return value


def _names_someone_else(a: Claim, b: Claim) -> bool:
    """True if a names an entity that b's claim does not mention."""
    other = normalise(b.text_en + " " + " ".join(e.name for e in b.entities))
    return any(
        fuzz.partial_ratio(normalise(e.name), other) < ENTITY_RATIO for e in a.entities if e.name
    )


def _numbers(text: str) -> set[str]:
    return set(re.findall(r"\d+(?:[.,]\d+)?", text))


def is_duplicate(a: Claim, b: Claim) -> bool:
    """Same claim stated twice. Similar sentences about different people or numbers are not."""
    if fuzz.token_set_ratio(normalise(a.text_en), normalise(b.text_en)) < DUPLICATE_RATIO:
        return False
    if _names_someone_else(a, b) and _names_someone_else(b, a):
        return False  # "X wants it" and "Y wants it"
    numbers_a, numbers_b = _numbers(a.text_en), _numbers(b.text_en)
    if numbers_a and numbers_b and numbers_a != numbers_b:
        return False  # "cut by 50%" and "cut by 30%"
    return True


def merge_duplicates(claims: list[Claim]) -> list[Claim]:
    """Merge claims that say the same thing, keeping every source they came from."""
    kept: list[Claim] = []
    for claim in claims:
        match = next((k for k in kept if is_duplicate(k, claim)), None)
        if match is None:
            kept.append(claim)
            continue
        if len(normalise(claim.text_en)) > len(normalise(match.text_en)):
            # Keep the more specific wording; the earlier claim keeps its quote and time.
            match.text, match.text_en = claim.text, claim.text_en
            match.entities += [e for e in claim.entities if e not in match.entities]
        for unit_id in claim.unit_ids:
            if unit_id not in match.unit_ids:
                match.unit_ids.append(unit_id)
        note = f"also stated in {claim.source}" + (f': "{claim.quote}"' if claim.quote else "")
        match.notes = f"{match.notes}; {note}" if match.notes else note
    return kept


def finalise(
    claims: list[Claim], max_claims: int, media_id: str | None = None
) -> tuple[list[Claim], list[RejectedClaim]]:
    claims = merge_duplicates(claims)
    for claim in claims:
        claim.priority = score(claim)
    ordered = sorted(claims, key=lambda c: (-c.priority, c.start if c.start is not None else 1e9))
    kept, overflow = ordered[:max_claims], ordered[max_claims:]
    kept.sort(key=lambda c: (c.start if c.start is not None else 1e9, not c.explicit))
    for number, claim in enumerate(kept, start=1):
        claim.claim_id = f"c{number}"
        claim.claim_uid = f"{media_id or 'unknown'}#{claim.claim_id}"
    rejected = [RejectedClaim(text=c.text_en, unit_ids=c.unit_ids,
                              reason=f"over the limit of {max_claims} claims") for c in overflow]
    return kept, rejected
