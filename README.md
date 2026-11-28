# vigie-claims

Extract checkable claims from a [video-to-context](https://github.com/wani-ham/youtube-shorts-to-text-context) record (`record.json` or `record.md`). Part of Vigie's fact-checking pipeline: this step finds claims; it never decides whether they are true.

```bash
uv venv && uv pip install -e ".[dev]"
cp .env.example .env            # set ANTHROPIC_API_KEY, or an OpenAI-compatible server
python -m vigie_claims.cli store/<media_id>/record.json      # writes claims.json next to it
python -m vigie_claims.cli record.md --units-only            # segmentation only, no LLM call
```

## How it works

| Step | Code or LLM | What it does |
| --- | --- | --- |
| 1. Load | code | Reads JSON or MD into one shape. |
| 2. Segment | code | Re-cuts speech into sentences (Whisper segments break at pauses). Drops burned-in captions that repeat the speech, keeps headlines and other on-screen text, keeps the lead of the post caption and sets channel boilerplate aside. Logos are context; `VISUAL` lines are never quotable. |
| 3. Select and type | LLM, low effort | Labels every unit: `factual_claim`, `mixed`, `opinion`, `call_to_action`, `other`. |
| 4. Decompose | LLM | For selected units only: resolves references, splits into atomic claims, writes each in the source language and English, with an exact quote, claim type, entities and claimant. Ambiguous units are returned as `cannot_disambiguate` instead of guessed. |
| 5. Implicit claims | LLM | What the video presents through framing: outlet branding, endorsements, setting. Each needs an observed basis (a unit, a logo, the uploader or sponsor); claims resting only on the vision model's interpretation are rejected. |
| 6. Validate | code | Rejects any claim whose quote is not in its source text, repairs wrong unit ids, flags entities not found in the record, merges duplicates (speech and caption saying the same thing), ranks by claim type and caps at 10. |

A failed LLM step is recorded in `errors` and the rest of the result is kept.

## Output: `claims.json`

`units` (what can be quoted), `dropped_text` (what was set aside and why), `unit_labels`, `claims`, `rejected` (with reasons) and `errors`. Each claim has `text`, `text_en`, `quote`, `unit_ids`, `source`, `start`/`end`, `explicit`, `claim_type`, `entities`, `claimant`, `checkable`, `priority`, `notes` and `warnings`. `claim_type` routes the claim to a verification method later.

## Model

Default `claude-opus-5-5` through the Anthropic SDK, with structured outputs and the server-side refusal fallback enabled. Set `CLAIMS_BASE_URL` and `CLAIMS_MODEL` for any OpenAI-compatible server, such as a self-hosted Mistral.

## Tests

```bash
pytest
```

Tests run on a real record (`tests/samples/fox_canon_law.*`) with a fake model, so they need no API key.
