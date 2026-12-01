"""Data shapes shared by every stage, from the loaded record to the claim set."""

from typing import Literal

from pydantic import BaseModel, Field

# Where a piece of text came from. VISUAL descriptions are model interpretations and
# never become quotable units, so they have no source label here.
UnitSource = Literal["audio", "on_screen", "on_screen:headline", "on_screen:other", "post_caption"]


class TimedText(BaseModel):
    """One line of a video-to-context record, before segmentation."""

    kind: Literal["audio", "on_screen", "visual"]
    start: float
    end: float
    text: str
    # For on-screen text: caption, headline, watermark, logo or other.
    subkind: str | None = None


class RecordHeader(BaseModel):
    """What the record says about the post itself: context, never claims on its own."""

    media_id: str | None = None
    source_url: str | None = None
    platform: str | None = None
    uploader: str | None = None
    video_id: str | None = None
    channel_id: str | None = None
    channel_url: str | None = None
    sponsor: str | None = None
    ad_id: str | None = None
    advertiser_id: str | None = None
    published: str | None = None
    spoken_language: str | None = None
    post_caption: str | None = None
    visual_summary: str | None = None
    footage_type: str | None = None
    source_footage: str | None = None
    editing_techniques: list[str] = Field(default_factory=list)


class SourceRef(BaseModel):
    """Which video, channel and advertiser a claim set came from, by stable IDs."""

    platform: str | None = None
    url: str | None = None
    video_id: str | None = None
    channel_id: str | None = None
    channel_url: str | None = None
    uploader: str | None = None
    advertiser_id: str | None = None
    ad_id: str | None = None
    sponsor: str | None = None
    published: str | None = None

    @classmethod
    def from_header(cls, header: RecordHeader) -> "SourceRef":
        return cls(
            platform=header.platform, url=header.source_url, video_id=header.video_id,
            channel_id=header.channel_id, channel_url=header.channel_url,
            uploader=header.uploader, advertiser_id=header.advertiser_id, ad_id=header.ad_id,
            sponsor=header.sponsor, published=header.published,
        )


class LoadedRecord(BaseModel):
    header: RecordHeader
    items: list[TimedText]
    input_format: Literal["json", "md"]


class Unit(BaseModel):
    """A sentence-level piece of source text: the smallest thing a claim can quote."""

    unit_id: str
    source: UnitSource
    start: float | None = None
    end: float | None = None
    text: str
    # Times inside a Whisper segment are interpolated, so they are approximate.
    approximate_time: bool = False


class DroppedText(BaseModel):
    """Text left out of the units, kept so a reviewer can see why."""

    source: str
    start: float | None = None
    text: str
    reason: str
    duplicate_of: str | None = None


ClaimType = Literal[
    "event",                # something happened, or someone did something
    "statement_attribution",  # someone said or claimed something
    "statistic",            # a number, amount or measured quantity
    "definition_or_fact",   # a general factual statement about the world
    "endorsement",          # a person or organisation backs a product or cause
    "impersonation",        # the media presents itself as another person's or outlet's content
    "financial_promise",    # earnings, returns or prices offered
    "prediction",
    "other",
]


class Entity(BaseModel):
    name: str
    type: Literal["person", "organization", "place", "product", "law_or_policy", "other"]


class Claim(BaseModel):
    claim_id: str
    # Unique across videos: "{media_id}#{claim_id}", or "unknown#c1" without a media_id.
    claim_uid: str = ""
    text: str = Field(description="Standalone claim in the source language")
    text_en: str = Field(description="Canonical English form for search and matching")
    language: str | None = None
    quote: str | None = Field(None, description="Exact source text supporting the claim")
    unit_ids: list[str]
    source: str
    start: float | None = None
    end: float | None = None
    explicit: bool = True
    claim_type: ClaimType
    entities: list[Entity] = Field(default_factory=list)
    claimant: str
    checkable: bool = True
    priority: int = Field(0, description="Higher is more worth checking")
    notes: str | None = None
    warnings: list[str] = Field(default_factory=list)


class RejectedClaim(BaseModel):
    text: str
    unit_ids: list[str]
    reason: str


class UnitLabel(BaseModel):
    unit_id: str
    label: Literal["factual_claim", "mixed", "opinion", "call_to_action", "other"]
    checkable_part: str | None = None


class ClaimSet(BaseModel):
    """The output of claim extraction: one per video record."""

    schema_version: str = "claim-set/1"
    extractor_version: str
    media_id: str | None = None
    source_url: str | None = None
    source: SourceRef = Field(default_factory=SourceRef)
    input_format: str
    model: str | None = None
    units: list[Unit]
    dropped_text: list[DroppedText] = Field(default_factory=list)
    unit_labels: list[UnitLabel] = Field(default_factory=list)
    claims: list[Claim] = Field(default_factory=list)
    rejected: list[RejectedClaim] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
