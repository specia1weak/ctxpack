from pathlib import Path

from ctxpack.models import DetailLevel, ProjectionResult
from ctxpack.xlsx_engine import project_xlsx


class XlsxProjector:
    """[Phase 3] Excel (.xlsx) 投影器：支持目录总览、Sheet 间二次注水与 #Sheet/1-based 点名。"""

    extensions: tuple[str, ...] = (".xlsx",)

    def project(
        self,
        path: Path,
        budget_chars: int,
        detail: DetailLevel = "auto",
        max_scan_bytes: int = 10 * 1024 * 1024,
        max_cell_chars: int = 120,
        *,
        sheet: str | None = None,
    ) -> ProjectionResult:
        return project_xlsx(
            path,
            budget_chars,
            detail=detail,
            max_scan_bytes=max_scan_bytes,
            max_cell_chars=max_cell_chars,
            sheet=sheet,
        )
