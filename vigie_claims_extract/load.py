"""Read a video-to-context record (record.json or record.md) into one shape."""

import json
import re
from pathlib import Path

from .models import LoadedRecord, RecordHeader, TimedText

_TIMELINE = re.compile(
    r"^\[(?P<label>AUDIO|VISUAL|ON-SCREEN(?::(?P<sub>[A-Z]+))?) "
    r"(?P<m1>\d+):(?P<s1>\d{2})\D(?P<m2>\d+):(?P<s2>\d{2})\] (?P<text>.*)$"
)


def _date(value: str | None) -> str | None:
    if value and len(value) == 8 and value.isdigit():
        return f"{value[:4]}-{value[4:6]}-{value[6:]}"
    return value


def load_json(data: dict) -> LoadedRecord:
    source = data.get("source") or {}
    context = data.get("visual_context") or {}
    transcript = data.get("transcript") or {}
    header = RecordHeader(
        media_id=data.get("media_id"),
        source_url=source.get("url"),
        platform=source.get("platform"),
        uploader=source.get("uploader"),
        video_id=source.get("video_id"),
        channel_id=source.get("channel_id"),
        channel_url=source.get("channel_url"),
        sponsor=source.get("sponsor"),
        ad_id=source.get("ad_id"),
        advertiser_id=source.get("advertiser_id"),
        published=_date(source.get("upload_date")),
        spoken_language=transcript.get("language"),
        post_caption=source.get("post_caption"),
        visual_summary=context.get("summary"),
        footage_type=context.get("footage_type"),
        source_footage=context.get("source_footage"),
        editing_techniques=context.get("editing_techniques") or [],
    )
    items = [
        TimedText(kind="audio", start=s["start"], end=s["end"], text=s["text"])
        for s in transcript.get("segments") or []
    ]
    items += [
        TimedText(kind="on_screen", start=t["start"], end=t["end"], text=t["text"],
                  subkind=t.get("kind") or "caption")
        for t in data.get("on_screen_text") or []
    ]
    items += [
        TimedText(kind="visual", start=v["start"], end=v["end"], text=v["text"])
        for v in data.get("visual_descriptions") or []
    ]
    return LoadedRecord(header=header, items=_sorted(items), input_format="json")


def _frontmatter(text: str) -> tuple[dict[str, str], str]:
    if not text.startswith("---"):
        return {}, text
    end = text.find("\n---", 3)
    if end < 0:
        return {}, text
    fields = {}
    for line in text[3:end].strip().splitlines():
        key, sep, value = line.partition(":")
        if sep:
            fields[key.strip()] = value.strip().strip('"')
    return fields, text[end + 4 :]


def _unquote(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] == '"':
        return value[1:-1]
    return value


def load_md(text: str) -> LoadedRecord:
    fields, body = _frontmatter(text)
    header = RecordHeader(
        media_id=fields.get("media_id"),
        source_url=fields.get("source_url"),
        platform=fields.get("platform"),
        uploader=fields.get("uploader"),
        video_id=fields.get("video_id"),
        channel_id=fields.get("channel_id"),
        channel_url=fields.get("channel_url"),
        sponsor=fields.get("sponsor"),
        ad_id=fields.get("ad_id"),
        advertiser_id=fields.get("advertiser_id"),
        published=fields.get("published"),
        spoken_language=fields.get("spoken_language"),
        footage_type=fields.get("footage_type"),
        source_footage=fields.get("source_footage"),
    )
    items: list[TimedText] = []
    for line in body.splitlines():
        if line.startswith("POST CAPTION:"):
            header.post_caption = _unquote(line.removeprefix("POST CAPTION:"))
        elif line.startswith("SUMMARY:"):
            header.visual_summary = line.removeprefix("SUMMARY:").strip()
        elif line.startswith("EDITING:"):
            techniques = line.removeprefix("EDITING:").split(".")[0]
            header.editing_techniques = [t.strip() for t in techniques.split(",") if t.strip()]
        elif match := _TIMELINE.match(line):
            start = int(match["m1"]) * 60 + int(match["s1"])
            end = int(match["m2"]) * 60 + int(match["s2"])
            label = match["label"]
            if label == "AUDIO":
                kind, sub = "audio", None
            elif label == "VISUAL":
                kind, sub = "visual", None
            else:
                kind, sub = "on_screen", (match["sub"] or "caption").lower()
            items.append(TimedText(kind=kind, start=start, end=end, text=match["text"],
                                   subkind=sub))
    return LoadedRecord(header=header, items=_sorted(items), input_format="md")


def _sorted(items: list[TimedText]) -> list[TimedText]:
    return sorted(items, key=lambda i: (i.start, i.end))


def load_record(path: str | Path) -> LoadedRecord:
    path = Path(path)
    text = path.read_text(encoding="utf-8")
    if path.suffix.lower() == ".json" or text.lstrip().startswith("{"):
        return load_json(json.loads(text))
    return load_md(text)
