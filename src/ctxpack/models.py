from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

ResourceKind = Literal["media", "document", "data", "opaque"]
UnitRole = Literal["primary", "referenced_doc", "data_appendix"]
UnitFormat = Literal["markdown", "code", "plain"]
DetailLevel = Literal["auto", "full", "compact", "schema"]
FidelityLevel = Literal["L0", "L1", "L2", "L3"]
OutputMode = Literal["auto", "text", "pdf", "files"]


@dataclass(frozen=True)
class ResourceRef:
    """单个 ContentUnit 内部引用的外部本地资源（局部作用域）。"""

    raw_ref: str                   # 原文引用目标（不含 #fragment，如 "./chart.png"）
    kind: ResourceKind             # 完备互斥四分法：media | document | data | opaque
    resolved_path: Path            # 基于所属文档目录解析出的绝对路径
    exists: bool                   # 扫描时磁盘文件是否存在
    fragment: str | None = None    # 可选锚点，如 "./59.md#异常归因" -> "异常归因"
    is_embed: bool = False         # 是否为显式嵌入语法（如 ![]() 或 Obsidian ![[...]]）


@dataclass
class ContentUnit:
    """最小独立语义单元：自带内容、格式、元信息与局部资源映射表。"""

    title: str
    content: str
    role: UnitRole = "primary"
    format: UnitFormat = "markdown"
    source_path: Path | None = None
    code_lang: str = ""            # format == "code" 时的语言标识（如 "csv" / "json"）
    summary_note: str = ""         # 防幻觉声明（如省略范围或抽样说明）
    fidelity: FidelityLevel = "L0"
    relative_path: str = ""        # 目录/多源打包时用于树形展示的相对路径
    resources: list[ResourceRef] = field(default_factory=list)


@dataclass(frozen=True)
class ContextBudget:
    """贯通 Phase 2 与 Phase 3 的全局字符预算配置。"""

    max_appendix_chars: int = 60_000
    max_file_scan_bytes: int = 10 * 1024 * 1024
    max_cell_chars: int = 120


@dataclass
class ContextBundle:
    """全链路唯一共享中间表示（IR）。"""

    units: list[ContentUnit] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    content_mutated: bool = False
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def primary(self) -> ContentUnit | None:
        return self.units[0] if self.units else None

    @property
    def title(self) -> str:
        return self.primary.title if self.primary else "context"

    @property
    def total_chars(self) -> int:
        return sum(len(u.content) for u in self.units)

    @property
    def all_local_media(self) -> list[Path]:
        """跨所有单元去重并保序返回存在的本地图片绝对路径。"""
        seen: set[Path] = set()
        result: list[Path] = []
        for unit in self.units:
            for res in unit.resources:
                if res.kind == "media" and res.exists and res.resolved_path not in seen:
                    seen.add(res.resolved_path)
                    result.append(res.resolved_path)
        return result

    @property
    def has_local_media(self) -> bool:
        return any(
            res.kind == "media" and res.exists
            for unit in self.units
            for res in unit.resources
        )

    @property
    def requires_materialized_doc(self) -> bool:
        """
        安全闭环判定：--files 模式下是否必须将最终文本落盘为临时 .md，
        而不是直接把硬盘原文件写入剪贴板。
        """
        return (
            self.content_mutated
            or len(self.units) > 1
            or self.primary is None
            or self.primary.source_path is None
        )


@dataclass(frozen=True)
class ProjectionResult:
    """FileProjector 对单个叶子数据文件的投影输出。"""

    summary_note: str
    body: str
    code_lang: str
    fidelity: FidelityLevel
    truncated: bool


@dataclass(frozen=True)
class DeliveryResult:
    """输出策略交付完成后的统一回执，供 CLI 打印摘要与执行 -o/-r。"""

    mode_label: str
    summary: str
    preview_target: Path | None
    artifact_paths: list[Path] = field(default_factory=list)
