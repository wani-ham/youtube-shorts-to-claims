"""Command line: vigie-claims record.json [-o claims.json]."""

import argparse
import sys
from pathlib import Path

from .extract import extract_file
from .llm import ExtractionError, llm_from_env


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="vigie-claims",
        description="Extract checkable claims from a video-to-context record (JSON or MD).",
    )
    parser.add_argument("record", help="record.json or record.md")
    parser.add_argument("-o", "--out", help="where to write claims.json (default: next to the record)")
    parser.add_argument("--units-only", action="store_true",
                        help="segment only, with no LLM call")
    parser.add_argument("--no-implicit", action="store_true",
                        help="skip the implicit-claims step")
    parser.add_argument("--max-claims", type=int, default=10)
    args = parser.parse_args(argv)

    try:
        from dotenv import load_dotenv
        load_dotenv()
    except ImportError:
        pass

    try:
        llm = None if args.units_only else llm_from_env()
        claim_set = extract_file(args.record, llm, implicit=not args.no_implicit,
                                 max_claims=args.max_claims)
    except ExtractionError as exc:
        print(f"error: {exc.code}: {exc.message}", file=sys.stderr)
        return 2

    out = Path(args.out) if args.out else Path(args.record).with_name("claims.json")
    out.write_text(claim_set.model_dump_json(indent=2) + "\n", encoding="utf-8")

    print(f"{len(claim_set.units)} units, {len(claim_set.claims)} claims, "
          f"{len(claim_set.rejected)} rejected -> {out}")
    for claim in claim_set.claims:
        kind = "explicit" if claim.explicit else "implicit"
        print(f"  {claim.claim_id} [{claim.claim_type}, {kind}] {claim.text_en}")
    for error in claim_set.errors:
        print(f"  error: {error}", file=sys.stderr)
    return 1 if claim_set.errors else 0


if __name__ == "__main__":
    sys.exit(main())
