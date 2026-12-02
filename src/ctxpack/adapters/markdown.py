import re
from pathlib import Path
from urllib.parse import unquote

from ctxpack.pipeline import ContextPayload

MD_IMG_RE = re.compile(r"!\[[^\]]*\]\((<[^>]+>|[^)]+)\)")
HTML_IMG_RE = re.compile(r'<img\b[^>]*?\bsrc=["\']([^"\']+)["\']', re.IGNORECASE)


def _clean_md_target(raw: str) -> str:
    raw = raw.strip()
    if raw.startswith("<") and raw.endswith(">"):
        return raw[1:-1].strip()
    return re.split(r'\s+["\']', raw, maxsplit=1)[0].strip()


def resolve_local_image(target: str, md_path: Path) -> tuple[Path | None, Path | None]:
    if not target or target.startswith(("http://", "https://", "data:")):
        return None, None
    clean = unquote(target.removeprefix("file://"))
    resolved = (md_path.parent / clean).resolve()
    return resolved, (resolved if resolved.is_file() else None)


def load_markdown(path: Path) -> ContextPayload:
    md_path = path.resolve()
    content = md_path.read_text(encoding="utf-8")

    raw_targets = [_clean_md_target(m) for m in MD_IMG_RE.findall(content)]
    raw_targets.extend(HTML_IMG_RE.findall(content))

    media_paths: list[Path] = []
    missing_media: list[tuple[str, Path]] = []
    seen: set[Path] = set()

    for target in raw_targets:
        resolved, valid = resolve_local_image(target, md_path)
        if valid:
            if valid not in seen:
                seen.add(valid)
                media_paths.append(valid)
        elif resolved:
            missing_media.append((target, resolved))

    return ContextPayload(
        source_path=md_path,
        content=content,
        has_local_media=bool(media_paths),
        media_paths=media_paths,
        metadata={"adapter": "markdown", "missing_media": missing_media},
    )