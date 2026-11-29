from pathlib import Path

import pytest

from vigie_claims_extract.extract import extract
from vigie_claims_extract.llm import ExtractionError
from vigie_claims_extract.load import load_record
from vigie_claims_extract.models import Entity, UnitLabel
from vigie_claims_extract.prompts import (
    DecompositionResult, DraftClaim, ImplicitDraft, ImplicitResult, SelectionResult,
)
from vigie_claims_extract.segment import caption_lead, segment, split_sentences
from vigie_claims_extract.validate import check_explicit, check_implicit, find_quote

SAMPLES = Path(__file__).parent / "samples"
JSON = SAMPLES / "fox_canon_law.json"
MD = SAMPLES / "fox_canon_law.md"


class FakeLLM:
    """Returns a canned answer per output shape and records each call."""

    model = "fake"

    def __init__(self, answers: dict, fail: set | None = None):
        self.answers = answers
        self.fail = fail or set()
        self.calls = []

    def parse(self, system, user, schema, effort="medium"):
        self.calls.append((schema.__name__, user))
        if schema.__name__ in self.fail:
            raise ExtractionError("llm_api_error", "boom")
        return self.answers[schema.__name__]


def units_of(path):
    record = load_record(path)
    return record, *segment(record)


# --- loading and segmentation --------------------------------------------------

@pytest.mark.parametrize("path", [JSON, MD])
def test_speech_is_recut_into_sentences(path):
    _, units, _ = units_of(path)
    speech = [u.text for u in units if u.source == "audio"]
    assert speech == [
        "Al-Sayed also tried to equate canon law from the Catholic Church with Sharia law in Islam.",
        "Canon law is the name for Christian law.",
        "Nobody is trying to push Sharia law on anyone else, just like I hope nobody is "
        "trying to push canon law on anybody else.",
    ]


@pytest.mark.parametrize("path", [JSON, MD])
def test_captions_that_repeat_speech_are_dropped(path):
    _, units, dropped = units_of(path)
    assert not [u for u in units if u.source == "on_screen"]
    repeats = [d for d in dropped if d.reason == "caption repeats the speech"]
    assert len(repeats) == 12
    assert {d.duplicate_of for d in repeats} == {"a1", "a2", "a3"}


@pytest.mark.parametrize("path", [JSON, MD])
def test_headline_kept_logo_and_visuals_are_not_units(path):
    _, units, dropped = units_of(path)
    assert [u.text for u in units if u.source == "on_screen:headline"] == [
        "EL-SAYED STUNS WITH SHARIA LAW COMPARISON"
    ]
    assert all("FOX NEWS" != u.text for u in units)
    assert any(d.text == "FOX NEWS" for d in dropped)
    assert all("microphone" not in u.text for u in units)


def test_post_caption_lead_and_boilerplate():
    lead, rest = caption_lead(
        "X tried to equate A with B. #news #us\n\nSubscribe: https://bit.ly/x\nWe are No. 1."
    )
    assert lead == "X tried to equate A with B."
    assert "Subscribe" in rest and "No. 1" in rest


def test_md_caption_is_cut_at_first_link():
    _, units, dropped = units_of(MD)
    captions = [u.text for u in units if u.source == "post_caption"]
    assert captions[0].startswith("Abdul El-Sayed tried to equate Canon Law")
    assert not any("http" in c or "#" in c for c in captions)
    assert any(d.source == "post_caption" for d in dropped)


def test_sentence_split_keeps_abbreviations_and_quotes():
    text = 'Dr. Martin said "it is over." Then the U.S. left. Prices rose 3.5 percent.'
    assert [text[a:b] for a, b in split_sentences(text)] == [
        'Dr. Martin said "it is over."', "Then the U.S. left.", "Prices rose 3.5 percent.",
    ]


# --- checks in code ------------------------------------------------------------

def test_quote_check_rejects_invented_quote_and_repairs_unit_id():
    record, units, _ = units_of(JSON)
    drafts = [
        DraftClaim(unit_ids=["a1"], text="Canon law is Christian law.",
                   text_en="Canon law is Christian law.",
                   quote="Canon law is the name for Christian law", claim_type="definition_or_fact",
                   claimant="unidentified speaker"),
        DraftClaim(unit_ids=["a3"], text="Sharia law is being imposed.",
                   text_en="Sharia law is being imposed on Michigan.",
                   quote="Sharia law is being imposed on Michigan", claim_type="event",
                   claimant="unidentified speaker"),
    ]
    claims, rejected = check_explicit(drafts, units, record.header, [])
    assert [c.unit_ids for c in claims] == [["a2"]]
    assert claims[0].start == 7.84
    assert rejected[0].reason.startswith("quote not found")


def test_quote_match_ignores_case_and_curly_quotes():
    _, units, _ = units_of(JSON)
    unit, exact = find_quote("CANON LAW IS THE NAME FOR CHRISTIAN LAW", units)
    assert unit.unit_id == "a2" and exact


def test_unknown_entity_is_flagged_not_dropped():
    record, units, _ = units_of(JSON)
    draft = DraftClaim(unit_ids=["a2"], text="t", text_en="Canon law is Christian law.",
                       quote="Canon law is the name for Christian law",
                       entities=[Entity(name="Vatican", type="organization")],
                       claimant="unidentified speaker", claim_type="definition_or_fact")
    claims, _ = check_explicit([draft], units, record.header, [])
    assert claims[0].warnings == ["entity not found in the record: Vatican"]


def test_implicit_claim_needs_an_observed_basis():
    record, units, _ = units_of(JSON)
    drafts = [
        ImplicitDraft(text="t", text_en="The remarks come from one continuous interview.",
                      claim_type="event", claimant="Fox News",
                      basis=["Source footage", "Visual summary"]),
        ImplicitDraft(text="t", text_en="The clip was aired on Jesse Watters Primetime.",
                      claim_type="event", claimant="Fox News",
                      basis=["p1", "Logos and watermarks on screen"]),
    ]
    claims, rejected = check_implicit(drafts, units, record.header, ["FOX NEWS"])
    assert [c.text_en for c in claims] == ["The clip was aired on Jesse Watters Primetime."]
    assert claims[0].explicit is False and claims[0].quote is None
    assert "model interpretation" in rejected[0].reason


# --- end to end with a fake model ----------------------------------------------

def fake_answers():
    return {
        "SelectionResult": SelectionResult(labels=[
            UnitLabel(unit_id="a1", label="factual_claim"),
            UnitLabel(unit_id="h1", label="mixed", checkable_part="El-Sayed made a Sharia law comparison"),
            UnitLabel(unit_id="a2", label="factual_claim"),
            UnitLabel(unit_id="a3", label="opinion"),
            UnitLabel(unit_id="p1", label="factual_claim"),
            # Only the MD record has these: its caption has no paragraph break.
            UnitLabel(unit_id="p2", label="call_to_action"),
            UnitLabel(unit_id="p3", label="call_to_action"),
        ]),
        "DecompositionResult": DecompositionResult(claims=[
            DraftClaim(unit_ids=["a1"], text="Abdul El-Sayed equated Catholic canon law with Islamic Sharia law.",
                       text_en="Abdul El-Sayed equated Catholic canon law with Islamic Sharia law.",
                       quote="tried to equate canon law from the Catholic Church with Sharia law in Islam",
                       claim_type="statement_attribution", claimant="Fox News",
                       entities=[Entity(name="Abdul El-Sayed", type="person")],
                       notes="speech says Al-Sayed; caption spells El-Sayed"),
            DraftClaim(unit_ids=["p1"], text="Abdul El-Sayed equated canon law with Sharia law.",
                       text_en="Abdul El-Sayed equated canon law with Sharia law.",
                       quote="Abdul El-Sayed tried to equate Canon Law with Sharia Law",
                       claim_type="statement_attribution", claimant="Fox News"),
            DraftClaim(unit_ids=["p1"], text="Abdul El-Sayed appeared on Jesse Watters Primetime.",
                       text_en="Abdul El-Sayed appeared on Jesse Watters Primetime.",
                       quote="during an appearance on 'Jesse Watters Primetime.'",
                       claim_type="event", claimant="Fox News"),
            DraftClaim(unit_ids=["a2"], text="Canon law is the name for Christian law.",
                       text_en="Canon law is the name for Christian law.",
                       quote="Canon law is the name for Christian law",
                       claim_type="definition_or_fact", claimant="unidentified speaker"),
        ]),
        "ImplicitResult": ImplicitResult(claims=[]),
    }


@pytest.mark.parametrize("path", [JSON, MD])
def test_extract_end_to_end(path):
    llm = FakeLLM(fake_answers())
    result = extract(load_record(path), llm)
    assert [c[0] for c in llm.calls] == ["SelectionResult", "DecompositionResult", "ImplicitResult"]
    # Only selected units are sent as targets for decomposition.
    targets = llm.calls[1][1].split("Target units to extract claims from:")[1]
    assert "- a3" not in targets and "- a1" in targets
    # The speech and caption versions of the same claim are merged.
    texts = [c.text_en for c in result.claims]
    assert len(texts) == 3
    merged = result.claims[0]
    assert merged.unit_ids == ["a1", "p1"] and merged.source == "audio"
    assert "Jesse Watters Primetime" in " ".join(texts)
    assert [c.claim_id for c in result.claims] == ["c1", "c2", "c3"]
    assert result.errors == []


def test_failed_step_keeps_partial_result():
    llm = FakeLLM(fake_answers(), fail={"ImplicitResult"})
    result = extract(load_record(JSON), llm)
    assert result.claims and result.errors == ["implicit: llm_api_error: boom"]


def test_units_only_makes_no_call():
    result = extract(load_record(JSON), None)
    assert result.units and not result.claims and result.model is None


def test_max_claims_limit():
    result = extract(load_record(JSON), FakeLLM(fake_answers()), max_claims=1)
    assert len(result.claims) == 1
    assert any("over the limit" in r.reason for r in result.rejected)


# --- duplicates and claimants ----------------------------------------------------

def _claim(text_en, *names, unit="a1", quote="q"):
    from vigie_claims_extract.models import Claim
    return Claim(claim_id="", text=text_en, text_en=text_en, quote=quote, unit_ids=[unit],
                 source="audio", claim_type="statement_attribution", claimant="speaker",
                 entities=[Entity(name=n, type="person") for n in names])


def test_similar_claims_about_different_people_are_not_merged():
    from vigie_claims_extract.validate import merge_duplicates
    rogers = _claim("Mike Rogers wants a billionaire to make a second billion.", "Mike Rogers",
                    quote="That's what Mike Rogers wants.")
    trump = _claim("Donald Trump wants a billionaire to make a second billion.", "Donald Trump",
                   unit="a2", quote="That's what Donald Trump wants.")
    kept = merge_duplicates([rogers, trump])
    assert [c.quote for c in kept] == ["That's what Mike Rogers wants.",
                                       "That's what Donald Trump wants."]
    assert "Mike Rogers" in kept[0].text_en and "Donald Trump" in kept[1].text_en


def test_similar_claims_with_different_numbers_are_not_merged():
    from vigie_claims_extract.validate import merge_duplicates
    kept = merge_duplicates([_claim("Coffee cuts heart disease risk by 50%."),
                             _claim("Coffee cuts heart disease risk by 30%.", unit="a2")])
    assert len(kept) == 2


def test_more_specific_wording_of_the_same_claim_is_still_merged():
    from vigie_claims_extract.validate import merge_duplicates
    kept = merge_duplicates([_claim("A study proved coffee halves heart disease risk."),
                             _claim("A Harvard study proved coffee halves heart disease risk.",
                                    "Harvard", unit="p1")])
    assert len(kept) == 1 and kept[0].unit_ids == ["a1", "p1"]


def test_headline_claimant_is_the_publisher():
    record, units, _ = units_of(JSON)
    headline = next(u for u in units if u.source == "on_screen:headline")
    draft = DraftClaim(unit_ids=[headline.unit_id], text="t", text_en="El-Sayed compared laws.",
                       quote=headline.text[:20], claim_type="event", claimant="The Democrats")
    claims, _ = check_explicit([draft], units, record.header, [])
    assert claims[0].claimant == record.header.uploader
    assert "model said" in claims[0].notes
