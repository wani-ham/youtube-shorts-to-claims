"""Make a record from a YouTube link with video-to-context, ready for claim extraction."""

import sys
from pathlib import Path

from .llm import ExtractionError

INSTALL_HINT = 'Install the video extra: uv pip install -e ".[video]"'


def is_link(value: str) -> bool:
    return value.startswith(("http://", "https://"))


def record_from_url(url: str, store: str | Path = "store", force: bool = False) -> Path:
    """Run video-to-context on a link and return the path of the record.json it wrote.

    A link already processed is read back from the store unless force is set.
    """
    try:
        from video_to_context.models import PipelineError
        from video_to_context.paths import load_settings
        from video_to_context.run import process
    except ImportError as exc:
        raise ExtractionError("video_not_installed", f"video-to-context is missing. {INSTALL_HINT}") from exc

    load_settings()  # VISION_* settings, from ./.env or ~/.video-to-context/.env
    try:
        record = process(url=url, out=store, force=force)
    except PipelineError as exc:
        raise ExtractionError(f"video_{exc.code}", exc.message) from exc

    path = Path(store) / record.media_id.removeprefix("sha256:") / "record.json"
    if not path.is_file():
        raise ExtractionError("video_no_record", f"video-to-context did not write {path}.")
    if record.pipeline.status != "complete":
        print(f"warning: the video record is {record.pipeline.status}; claims may be missing.", file=sys.stderr)
    return path
