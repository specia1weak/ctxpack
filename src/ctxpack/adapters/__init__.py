from pathlib import Path

from ctxpack.adapters.directory_adapter import DirectoryAdapter
from ctxpack.adapters.html_adapter import HtmlAdapter
from ctxpack.adapters.markdown_adapter import MarkdownAdapter
from ctxpack.adapters.parquet_adapter import ParquetAdapter
from ctxpack.adapters.plain_adapter import PlainAdapter
from ctxpack.adapters.xlsx_adapter import XlsxAdapter
from ctxpack.protocols import Adapter, RunConfig

_REGISTERED_ADAPTERS: tuple[Adapter, ...] = (
    MarkdownAdapter(),
    HtmlAdapter(),
    XlsxAdapter(),
    ParquetAdapter(),
    PlainAdapter(),
)

ADAPTERS: dict[str, Adapter] = {
    ext: adapter
    for adapter in _REGISTERED_ADAPTERS
    for ext in adapter.extensions
}


def get_adapter(path: Path, config: RunConfig | None = None) -> Adapter | None:
    if path.is_dir():
        return DirectoryAdapter(config=config)

    if config and config.as_plain:
        return PlainAdapter()

    suffix = path.suffix.lower()
    if suffix in HtmlAdapter.extensions:
        return HtmlAdapter(
            selector=config.html_selector if config else None,
            raw_html=config.raw_html if config else False,
        )
    if suffix in XlsxAdapter.extensions:
        return XlsxAdapter(
            budget=config.budget if config else None,
            detail=config.detail if config else "auto",
            sheet=config.sheet if config else None,
        )
    if suffix in ParquetAdapter.extensions:
        return ParquetAdapter(
            budget=config.budget if config else None,
            detail=config.detail if config else "auto",
        )
    return ADAPTERS.get(suffix)


def supported_extensions() -> tuple[str, ...]:
    return tuple(ADAPTERS.keys())


__all__ = [
    "ADAPTERS",
    "DirectoryAdapter",
    "HtmlAdapter",
    "MarkdownAdapter",
    "ParquetAdapter",
    "PlainAdapter",
    "XlsxAdapter",
    "get_adapter",
    "supported_extensions",
]
