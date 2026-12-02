from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from ctxpack.models import (
    ContextBudget,
    ContextBundle,
    DeliveryResult,
    DetailLevel,
    OutputMode,
    ProjectionResult,
)


@dataclass(frozen=True)
class RunConfig:
    """单次 CLI 执行的不可变配置快照。"""

    output_mode: OutputMode = "auto"
    max_doc_depth: int = 0
    embed_data: bool = True
    detail: DetailLevel = "auto"
    budget: ContextBudget = field(default_factory=ContextBudget)
    enable_redact: bool = False
    as_plain: bool = False
    html_selector: str | None = None
    raw_html: bool = False
    sheet: str | None = None
    respect_gitignore: bool = False
    include_globs: tuple[str, ...] = ()
    exclude_globs: tuple[str, ...] = ()


class Adapter(Protocol):
    """[Phase 1] 将本地文件解析为初始 ContextBundle。"""

    extensions: tuple[str, ...]

    def load(self, path: Path) -> ContextBundle: ...


Middleware = Callable[[ContextBundle], ContextBundle]


class FileProjector(Protocol):
    """[Phase 3] 将单个叶子数据文件按给定字符预算投影为文本。"""

    extensions: tuple[str, ...]

    def project(
        self,
        path: Path,
        budget_chars: int,
        detail: DetailLevel = "auto",
        max_scan_bytes: int = 10 * 1024 * 1024,
        max_cell_chars: int = 120,
    ) -> ProjectionResult: ...


class OutputStrategy(Protocol):
    """[Phase 4b] 消费 ContextBundle 并交付至系统剪贴板。"""

    def deliver(self, bundle: ContextBundle) -> DeliveryResult: ...
