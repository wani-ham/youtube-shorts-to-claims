"""Command line: vigie-claims-extract (record.json | record.md | YouTube link) [-o claims.json]."""

import argparse
import sys
from pathlib import Path

from .extract import extract_file
from .llm import ExtractionError, llm_from_env
from .report import LIST_NAME, claim_list
from .video import is_link, record_from_url


SETTINGS_DIR = Path.home() / ".vigie-claims-extract"


def load_settings() -> None:
    """Read ./.env, then ~/.vigie-claims-extract/.env. Real environment variables always win."""
    from dotenv import load_dotenv

    load_dotenv(Path.cwd() / ".env")
    load_dotenv(SETTINGS_DIR / ".env")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="vigie-claims-extract",
        description="Extract checkable claims from a video-to-context record (JSON or MD), "
                    "or from a YouTube link, which is turned into a record first.",
    )
    parser.add_argument("record", help="record.json, record.md, or a YouTube link")
    parser.add_argument("-o", "--out", help="where to write claims.json (default: next to the record)")
    parser.add_argument("--units-only", action="store_true",
                        help="segment only, with no LLM call")
    parser.add_argument("--no-implicit", action="store_true",
                        help="skip the implicit-claims step")
    parser.add_argument("--max-claims", type=int, default=10)
    parser.add_argument("--store", default="store",
                        help="where records made from a link are kept (default: store)")
    parser.add_argument("--force", action="store_true",
                        help="process a link again instead of reusing its saved record")
    args = parser.parse_args(argv)

    load_settings()

    try:
        llm = None if args.units_only else llm_from_env()  # fail on bad settings before a download
        record = args.record
        if is_link(record):
            print("making the video record (this can take a few minutes)...", file=sys.stderr)
            record = record_from_url(record, args.store, force=args.force)
            print(f"record: {record}", file=sys.stderr)
        claim_set = extract_file(record, llm, implicit=not args.no_implicit,
                                 max_claims=args.max_claims)
    except ExtractionError as exc:
        print(f"error: {exc.code}: {exc.message}", file=sys.stderr)
        return 2

    out = Path(args.out) if args.out else Path(record).with_name("claims.json")
    out.write_text(claim_set.model_dump_json(indent=2) + "\n", encoding="utf-8")
    listing = out.with_name(LIST_NAME)
    listing.write_text(claim_list(claim_set), encoding="utf-8")

    print(f"{len(claim_set.units)} units, {len(claim_set.claims)} claims, "
          f"{len(claim_set.rejected)} rejected -> {out}, {listing.name}")
    for claim in claim_set.claims:
        kind = "explicit" if claim.explicit else "implicit"
        print(f"  {claim.claim_id} [{claim.claim_type}, {kind}] {claim.text_en}")
    for error in claim_set.errors:
        print(f"  error: {error}", file=sys.stderr)
    return 1 if claim_set.errors else 0


if __name__ == "__main__":
    sys.exit(main())
