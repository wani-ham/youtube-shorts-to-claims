import json
import shutil
from pathlib import Path

import pytest

from vigie_claims_extract import cli, video
from vigie_claims_extract.llm import ExtractionError, llm_from_env

SAMPLE = Path(__file__).parent / "samples" / "fox_canon_law.json"


def test_is_link():
    assert video.is_link("https://www.youtube.com/shorts/F3Ap9I1BWPY")
    assert not video.is_link("store/abc/record.json")


def test_link_is_turned_into_a_record_then_extracted(tmp_path, monkeypatch):
    record = tmp_path / "abc" / "record.json"
    record.parent.mkdir()
    shutil.copy(SAMPLE, record)
    calls = []

    def fake_record_from_url(url, store, force=False):
        calls.append((url, store, force))
        return record

    monkeypatch.setattr(cli, "record_from_url", fake_record_from_url)
    code = cli.main(["https://youtu.be/x", "--units-only", "--store", str(tmp_path)])

    assert code == 0
    assert calls == [("https://youtu.be/x", str(tmp_path), False)]
    claims = json.loads((record.parent / "claims.json").read_text())
    assert claims["units"]


def test_missing_model_fails_before_any_download(monkeypatch, capsys):
    for name in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAIMS_BASE_URL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(cli, "record_from_url", lambda *a, **k: pytest.fail("downloaded"))
    monkeypatch.setattr(cli, "load_settings", lambda: None)

    assert cli.main(["https://youtu.be/x"]) == 2
    assert "llm_not_configured" in capsys.readouterr().err


def test_bad_timeout_is_rejected(monkeypatch):
    monkeypatch.setenv("CLAIMS_TIMEOUT_S", "soon")
    with pytest.raises(ExtractionError) as info:
        llm_from_env()
    assert info.value.code == "llm_bad_config"


def test_claim_list_is_written_next_to_claims_json(tmp_path):
    record = tmp_path / "record.json"
    shutil.copy(SAMPLE, record)

    assert cli.main([str(record), "--units-only"]) == 0
    listing = (tmp_path / "claim_list.md").read_text()
    assert listing.startswith("# Claims extracted")
    assert "No claims were extracted." in listing


def test_claim_list_shows_each_claim():
    from vigie_claims_extract.models import Claim, ClaimSet
    from vigie_claims_extract.report import claim_list

    claim = Claim(claim_id="c1", text="Le café réduit le risque.", text_en="Coffee cuts the risk.",
                  language="fr", quote="Le café réduit le risque.", unit_ids=["a1"],
                  source="audio", start=3.2, end=7.9, claim_type="statistic",
                  claimant="the presenter", warnings=["entity not found in record: Harvard"])
    text = claim_list(ClaimSet(extractor_version="0", input_format="json", model="m",
                               units=[], claims=[claim]))
    assert "### c1. Coffee cuts the risk." in text
    assert "**Original (fr):** Le café réduit le risque." in text
    assert "audio, 00:03–00:07 (units a1)" in text
    assert "⚠️ entity not found in record: Harvard" in text


def test_units_only_writes_source_ids(tmp_path):
    sample = SAMPLE.with_name("fox_canon_law_ids.json")
    out = tmp_path / "claims.json"
    assert cli.main([str(sample), "--units-only", "-o", str(out)]) == 0
    source = json.loads(out.read_text())["source"]
    assert source["channel_id"] == "UC_TEST_CHANNEL"
    assert source["video_id"] == "VIDEO_ID_TEST"
