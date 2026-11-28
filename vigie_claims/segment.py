"""Turn a loaded record into sentence-level units that claims can quote.

Whisper segments break at pauses, not at sentence ends, and burned-in captions
usually repeat the speech a few words at a time. This step re-cuts speech into
sentences, drops captions that only repeat the audio, and keeps the lead of the
post caption while setting channel boilerplate aside.
"""

import re
from dataclasses import dataclass

from rapidfuzz import fuzz

from .models import DroppedText, LoadedRecord, TimedText, Unit

# Sentence end: . ! ? or … (optionally followed by a closing quote or bracket),
# then whitespace. Abbreviations are protected below.
_SENTENCE_END = re.compile(r"(?<=[.!?…])([\"'»”)\]]*)\s+")
_ABBREVIATIONS = (
    "mr.", "mrs.", "ms.", "dr.", "st.", "jr.", "sr.", "prof.", "vs.", "etc.", "e.g.", "i.e.",
    "u.s.", "u.k.", "no.", "m.", "mme.", "mlle.", "av.", "env.",
)
_URL = re.compile(r"https?://\S+|www\.\S+", re.IGNORECASE)
_HASHTAG = re.compile(r"(?:^|\s)#[\w-]+")

CAPTION_DUPLICATE_RATIO = 80  # partial match of a caption fragment against nearby speech
CAPTION_WINDOW_S = 3.0        # captions can lag or lead the speech by a few seconds
CAPTION_GROUP_GAP_S = 2.0     # caption fragments closer than this form one text
MIN_FRAGMENT_CHARS = 4


def clean(text: str | None) -> str:
    return " ".join((text or "").split())


def split_sentences(text: str) -> list[tuple[int, int]]:
    """Return (start, end) character spans of sentences in text."""
    spans = []
    start = 0
    for match in _SENTENCE_END.finditer(text):
        stop = match.start() + len(match.group(1))  # keep closing quotes in the sentence
        candidate = text[start : match.start()].strip()
        last_word = candidate.rsplit(" ", 1)[-1].lower() if candidate else ""
        if last_word in _ABBREVIATIONS or re.fullmatch(r"(?:[a-z]\.){1,3}", last_word):
            continue
        # A lowercase word after the stop means an abbreviation, not a new sentence.
        if text[match.end() : match.end() + 1].islower():
            continue
        spans.append((start, stop))
        start = match.end()
    if text[start:].strip():
        spans.append((start, len(text)))
    return [(a, b) for a, b in spans if text[a:b].strip()]


@dataclass
class _Piece:
    char_start: int
    char_end: int
    start: float
    end: float


def _time_at(pieces: list[_Piece], offset: int) -> tuple[float, bool]:
    """Time at a character offset, interpolated inside a segment.

    Returns the time and whether it is exact (a segment boundary).
    """
    for piece in pieces:
        if piece.char_start <= offset <= piece.char_end:
            if offset == piece.char_start:
                return piece.start, True
            if offset == piece.char_end:
                return piece.end, True
            share = (offset - piece.char_start) / max(1, piece.char_end - piece.char_start)
            return piece.start + share * (piece.end - piece.start), False
    last = pieces[-1]
    return last.end, True


def audio_units(segments: list[TimedText]) -> list[Unit]:
    text = ""
    pieces: list[_Piece] = []
    for segment in segments:
        words = clean(segment.text)
        if not words:
            continue
        if text:
            text += " "
        pieces.append(_Piece(len(text), len(text) + len(words), segment.start, segment.end))
        text += words
    if not pieces:
        return []

    units = []
    for number, (a, b) in enumerate(split_sentences(text), start=1):
        lead = len(text[a:b]) - len(text[a:b].lstrip())
        a += lead
        start, exact_start = _time_at(pieces, a)
        end, exact_end = _time_at(pieces, b)
        units.append(Unit(
            unit_id=f"a{number}", source="audio", start=round(start, 2), end=round(end, 2),
            text=text[a:b].strip(), approximate_time=not (exact_start and exact_end),
        ))
    return units


def _speech_near(audio: list[Unit], start: float, end: float) -> list[Unit]:
    return [
        u for u in audio
        if u.start is not None and u.end is not None
        and u.start - CAPTION_WINDOW_S <= end and u.end + CAPTION_WINDOW_S >= start
    ]


def _repeats_speech(text: str, audio: list[Unit], start: float, end: float) -> Unit | None:
    """The audio unit a caption repeats, if any."""
    fragment = text.casefold()
    if len(fragment) < MIN_FRAGMENT_CHARS:
        return None
    best, best_score = None, 0.0
    for unit in _speech_near(audio, start, end):
        score = fuzz.partial_ratio(fragment, unit.text.casefold())
        if score > best_score:
            best, best_score = unit, score
    return best if best_score >= CAPTION_DUPLICATE_RATIO else None


def caption_lead(caption: str | None) -> tuple[str, str]:
    """Split a post caption into its lead text and the boilerplate after it.

    The lead is the first paragraph, cut at the first link. Channels append
    subscribe prompts, link lists and self-promotion after it.
    """
    if not caption:
        return "", ""
    first, _, rest = caption.strip().partition("\n\n")
    url = _URL.search(first)
    if url:
        rest = (first[url.start():] + " " + rest).strip()
        first = first[: url.start()]
    lead = clean(_HASHTAG.sub(" ", first))
    return lead, clean(rest)


def segment(record: LoadedRecord) -> tuple[list[Unit], list[DroppedText]]:
    dropped: list[DroppedText] = []
    audio = audio_units([i for i in record.items if i.kind == "audio"])
    units: list[Unit] = list(audio)

    captions: list[TimedText] = []
    seen_overlays: set[str] = set()
    counters = {"on_screen": 0, "on_screen:headline": 0, "on_screen:other": 0}
    prefixes = {"on_screen": "s", "on_screen:headline": "h", "on_screen:other": "o"}

    def add(source: str, start: float | None, end: float | None, text: str) -> None:
        counters[source] += 1
        units.append(Unit(unit_id=f"{prefixes[source]}{counters[source]}", source=source,
                          start=start, end=end, text=text))

    for item in record.items:
        if item.kind == "visual":
            continue  # a model's interpretation: context, never a quote
        if item.kind != "on_screen":
            continue
        text = clean(item.text)
        if not text:
            continue
        sub = item.subkind or "caption"
        if sub in ("logo", "watermark"):
            dropped.append(DroppedText(source=f"on_screen:{sub}", start=item.start, text=text,
                                       reason="branding: used as context, not as a claim"))
            continue
        if sub == "caption":
            duplicate = _repeats_speech(text, audio, item.start, item.end)
            if duplicate:
                dropped.append(DroppedText(source="on_screen", start=item.start, text=text,
                                           reason="caption repeats the speech",
                                           duplicate_of=duplicate.unit_id))
            else:
                captions.append(item)
            continue
        key = text.casefold()
        if key in seen_overlays:
            continue
        seen_overlays.add(key)
        source = "on_screen:headline" if sub == "headline" else "on_screen:other"
        add(source, item.start, item.end, text)

    # Captions that add text of their own: join nearby fragments, then cut into sentences.
    groups: list[list[TimedText]] = []
    for item in captions:
        if groups and item.start - groups[-1][-1].end <= CAPTION_GROUP_GAP_S:
            groups[-1].append(item)
        else:
            groups.append([item])
    for group in groups:
        text = clean(" ".join(i.text for i in group))
        for a, b in split_sentences(text):
            add("on_screen", group[0].start, group[-1].end, text[a:b].strip())

    lead, boilerplate = caption_lead(record.header.post_caption)
    for number, (a, b) in enumerate(split_sentences(lead), start=1):
        units.append(Unit(unit_id=f"p{number}", source="post_caption", text=lead[a:b].strip()))
    if boilerplate:
        dropped.append(DroppedText(source="post_caption", text=boilerplate[:500],
                                   reason="post caption boilerplate after the lead"))

    timed = sorted((u for u in units if u.start is not None), key=lambda u: (u.start, u.unit_id))
    untimed = [u for u in units if u.start is None]
    return timed + untimed, dropped
