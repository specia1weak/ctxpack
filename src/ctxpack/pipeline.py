from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass
class ContextPayload:
    source_path: Path | None
    content: str
    has_local_media: bool = False
    media_paths: list[Path] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)


Middleware = Callable[[ContextPayload], ContextPayload]


def run_pipeline(
    payload: ContextPayload,
    middlewares: list[Middleware] | None = None,
) -> ContextPayload:
    for mw in middlewares or []:
        payload = mw(payload)
    return payload