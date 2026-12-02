from pathlib import Path

from ctxpack.projectors.csv_projector import CsvProjector
from ctxpack.projectors.json_projector import JsonProjector
from ctxpack.projectors.log_projector import LogProjector
from ctxpack.projectors.parquet_projector import ParquetProjector
from ctxpack.projectors.text_projector import TextProjector
from ctxpack.projectors.xlsx_projector import XlsxProjector
from ctxpack.protocols import FileProjector

_DEFAULT_PROJECTOR = TextProjector()

_REGISTERED_PROJECTORS: tuple[FileProjector, ...] = (
    CsvProjector(),
    XlsxProjector(),
    ParquetProjector(),
    JsonProjector(),
    LogProjector(),
    _DEFAULT_PROJECTOR,
)

PROJECTORS: dict[str, FileProjector] = {
    ext: projector
    for projector in _REGISTERED_PROJECTORS
    for ext in projector.extensions
}


def get_projector(path: Path) -> FileProjector:
    return PROJECTORS.get(path.suffix.lower(), _DEFAULT_PROJECTOR)


__all__ = [
    "PROJECTORS",
    "CsvProjector",
    "JsonProjector",
    "LogProjector",
    "ParquetProjector",
    "TextProjector",
    "XlsxProjector",
    "get_projector",
]
