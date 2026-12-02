from pathlib import Path

from ctxpack.models import DetailLevel, ProjectionResult
from ctxpack.parquet_engine import project_parquet


class ParquetProjector:
    """[Phase 3] Apache Parquet (.parquet) 高速投影器。"""

    extensions: tuple[str, ...] = (".parquet",)

    def project(
        self,
        path: Path,
        budget_chars: int,
        detail: DetailLevel = "auto",
        max_scan_bytes: int = 10 * 1024 * 1024,
        max_cell_chars: int = 120,
    ) -> ProjectionResult:
        return project_parquet(
            path,
            budget_chars,
            detail=detail,
            max_scan_bytes=max_scan_bytes,
            max_cell_chars=max_cell_chars,
        )
