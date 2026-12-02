from pathlib import Path

from ctxpack.tabular import format_bytes, truncate_cell


def decode_bytes(raw: bytes) -> str:
    for encoding in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def read_text_with_limit(path: Path, max_scan_bytes: int) -> tuple[str, bool, int]:
    """按熔断字节上限流式读取文本，返回 (text, oversized, file_size)。"""
    file_size = path.stat().st_size
    oversized = file_size > max_scan_bytes
    with path.open("rb") as f:
        raw = f.read(max_scan_bytes)

    text = decode_bytes(raw)
    if oversized:
        last_nl = text.rfind("\n")
        if last_nl > 0:
            text = text[:last_nl]
    return text, oversized, file_size


__all__ = ["decode_bytes", "format_bytes", "read_text_with_limit", "truncate_cell"]
