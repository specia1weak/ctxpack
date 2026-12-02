from pathlib import Path

from ctxpack.models import ContentUnit, ContextBudget, ContextBundle, DetailLevel
from ctxpack.parquet_engine import project_parquet


class ParquetAdapter:
    """[Phase 1] 本地 .parquet 列式数据文件适配器。"""

    extensions: tuple[str, ...] = (".parquet",)

    def __init__(
        self,
        *,
        budget: ContextBudget | None = None,
        detail: DetailLevel = "auto",
    ) -> None:
        self.budget = budget or ContextBudget()
        self.detail = detail

    def load(self, path: Path) -> ContextBundle:
        pq_path = path.resolve()
        budget_chars = (
            self.budget.max_appendix_chars
            if self.budget.max_appendix_chars > 0
            else 60_000
        )
        proj = project_parquet(
            pq_path,
            budget_chars,
            detail=self.detail,
            max_scan_bytes=self.budget.max_file_scan_bytes,
            max_cell_chars=self.budget.max_cell_chars,
        )
        unit_format = "markdown" if proj.code_lang == "markdown" else "code"
        unit = ContentUnit(
            title=pq_path.stem,
            content=proj.body,
            role="primary",
            format=unit_format,
            source_path=pq_path,
            code_lang="" if unit_format == "markdown" else proj.code_lang,
            summary_note=proj.summary_note,
            fidelity=proj.fidelity,
        )
        return ContextBundle(
            units=[unit],
            content_mutated=True,
            metadata={"adapter": "parquet"},
        )
