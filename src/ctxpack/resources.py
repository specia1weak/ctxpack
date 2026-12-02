import html
from pathlib import Path
from urllib.parse import unquote

from ctxpack.models import ResourceKind, ResourceRef

MEDIA_EXTENSIONS = frozenset({".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg"})
EMBED_FALLBACK_MEDIA_EXTENSIONS = frozenset({".bmp", ".tif", ".tiff", ".ico", ".avif", ".heic"})
DOCUMENT_EXTENSIONS = frozenset({".md", ".markdown"})
DATA_EXTENSIONS = frozenset(
    {
        ".csv",
        ".tsv",
        ".xlsx",
        ".parquet",
        ".json",
        ".jsonl",
        ".log",
        ".txt",
        ".yaml",
        ".yml",
        ".toml",
        ".py",
        ".sql",
        ".sh",
        ".xml",
    }
)
KNOWN_OPAQUE_EXTENSIONS = frozenset(
    {".pdf", ".xls", ".zip", ".tar", ".gz", ".exe", ".bin", ".dmg"}
)
SKIP_SCHEMES = ("http://", "https://", "data:", "mailto:", "tel:", "javascript:", "ftp://")


def classify_resource(path: Path, *, is_embed: bool = False) -> ResourceKind:
    """按完备互斥四分法将本地资源归类为 media | document | data | opaque。"""
    suffix = path.suffix.lower()
    if suffix in MEDIA_EXTENSIONS:
        return "media"
    if suffix in DOCUMENT_EXTENSIONS:
        return "document"
    if suffix in DATA_EXTENSIONS:
        return "data"
    if suffix in KNOWN_OPAQUE_EXTENSIONS:
        return "opaque"
    if is_embed and (suffix in EMBED_FALLBACK_MEDIA_EXTENSIONS or suffix == ""):
        return "media"
    return "opaque"


def split_target_and_fragment(
    raw_target: str,
    base_dir: Path,
) -> tuple[str, str | None, Path] | None:
    """规范化本地引用目标并拆分可选 #fragment；非本地/纯锚点目标返回 None。"""
    raw = raw_target.strip()
    if not raw or raw.startswith(("#", "//")) or raw.lower().startswith(SKIP_SCHEMES):
        return None

    decoded = html.unescape(raw).removeprefix("file://")
    if "#" not in decoded:
        resolved = (base_dir / unquote(decoded)).resolve()
        return raw, None, resolved

    exact_candidate = (base_dir / unquote(decoded)).resolve()
    if exact_candidate.is_file():
        return raw, None, exact_candidate

    raw_path_part, raw_frag_part = raw.split("#", 1)
    decoded_path_part, decoded_frag_part = decoded.split("#", 1)
    if not decoded_path_part:
        return None

    resolved = (base_dir / unquote(decoded_path_part)).resolve()
    fragment = unquote(decoded_frag_part).strip() or None
    return raw_path_part, fragment, resolved


def resolve_resource(
    raw_target: str,
    base_dir: Path,
    *,
    is_embed: bool = False,
) -> ResourceRef | None:
    """将原始引用目标解析为带有局部作用域的 ResourceRef。"""
    parsed = split_target_and_fragment(raw_target, base_dir)
    if parsed is None:
        return None

    raw_ref, fragment, resolved = parsed
    if resolved.is_dir():
        return None

    kind = classify_resource(resolved, is_embed=is_embed)
    return ResourceRef(
        raw_ref=raw_ref,
        kind=kind,
        resolved_path=resolved,
        exists=resolved.is_file(),
        fragment=fragment,
        is_embed=is_embed,
    )
