from pathlib import Path

from ctxpack.models import ContentUnit, ContextBudget, ContextBundle, DetailLevel
from ctxpack.xlsx_engine import project_xlsx


class XlsxAdapter:
    """[Phase 1] 本地 .xlsx 工作簿适配器。"""

    extensions: tuple[str, ...] = (".xlsx",)

    def __init__(
        self,
        *,
        budget: ContextBudget | None = None,
        detail: DetailLevel = "auto",
        sheet: str | None = None,
    ) -> None:
        self.budget = budget or ContextBudget()
        self.detail = detail
        self.sheet = sheet

    def load(self, path: Path) -> ContextBundle:
        xlsx_path = path.resolve()
        budget_chars = (
            self.budget.max_appendix_chars
            if self.budget.max_appendix_chars > 0
            else 60_000
        )
        proj = project_xlsx(
            xlsx_path,
            budget_chars,
            detail=self.detail,
            max_scan_bytes=self.budget.max_file_scan_bytes,
            max_cell_chars=self.budget.max_cell_chars,
            sheet=self.sheet,
        )

        unit = ContentUnit(
            title=xlsx_path.stem,
            content=f"# {xlsx_path.stem}\n\n{proj.body}",
            role="primary",
            format="markdown",
            source_path=xlsx_path,
            summary_note=proj.summary_note,
            fidelity=proj.fidelity,
        )
        return ContextBundle(
            units=[unit],
            content_mutated=True,
            metadata={"adapter": "xlsx"},
        )
