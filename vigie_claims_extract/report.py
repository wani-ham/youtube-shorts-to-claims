"""A readable list of the claims in a ClaimSet, written next to claims.json."""

from .models import Claim, ClaimSet

LIST_NAME = "claim_list.md"


def _time(seconds: float | None) -> str:
    if seconds is None:
        return ""
    whole = int(seconds)
    return f"{whole // 60:02d}:{whole % 60:02d}"


def _span(claim: Claim) -> str:
    start, end = _time(claim.start), _time(claim.end)
    if not start:
        return ""
    return f"{start}–{end}" if end and end != start else start


def _one_line(text: str) -> str:
    return " ".join(text.split())


def _claim(claim: Claim) -> list[str]:
    kind = "explicit" if claim.explicit else "implicit"
    where = ", ".join(part for part in (claim.source, _span(claim)) if part)
    lines = [f"### {claim.claim_id}. {_one_line(claim.text_en)}", ""]
    in_english = (claim.language or "").casefold().startswith("en")
    if claim.text.strip() != claim.text_en.strip() and not in_english:
        lines.append(f"- **Original ({claim.language or 'source'}):** {_one_line(claim.text)}")
    if claim.quote:
        lines.append(f"- **Quote:** “{_one_line(claim.quote)}”")
    lines.append(f"- **Type:** `{claim.claim_type}`, {kind}"
                 + ("" if claim.checkable else ", not checkable"))
    lines.append(f"- **Claimant:** {claim.claimant}")
    if claim.unit_ids:
        where += f" (units {', '.join(claim.unit_ids)})"
    if where:
        lines.append(f"- **Where:** {where}")
    if claim.entities:
        lines.append("- **Entities:** " + ", ".join(f"{e.name} ({e.type})" for e in claim.entities))
    if claim.notes:
        lines.append(f"- **Notes:** {_one_line(claim.notes)}")
    for warning in claim.warnings:
        lines.append(f"- ⚠️ {_one_line(warning)}")
    lines.append("")
    return lines


def claim_list(claim_set: ClaimSet) -> str:
    lines = ["# Claims extracted", ""]
    if claim_set.source_url:
        lines.append(f"- **Video:** {claim_set.source_url}")
    lines.append(f"- **Model:** {claim_set.model or 'none (units only)'}")
    lines.append(f"- **Claims:** {len(claim_set.claims)}, rejected: {len(claim_set.rejected)}")
    lines += ["", "> Claims are what the video says or presents, not checked facts.", ""]

    if claim_set.claims:
        lines += ["## Claims", ""]
        for claim in claim_set.claims:
            lines += _claim(claim)
    else:
        lines += ["No claims were extracted.", ""]

    if claim_set.rejected:
        lines += ["## Rejected", ""]
        lines += [f"- {_one_line(r.text)} — *{r.reason}*" for r in claim_set.rejected]
        lines.append("")
    if claim_set.errors:
        lines += ["## Errors", ""]
        lines += [f"- {_one_line(e)}" for e in claim_set.errors]
        lines.append("")
    return "\n".join(lines)
