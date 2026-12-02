from pathlib import Path
import re

from ctxpack.models import DetailLevel, ProjectionResult
from ctxpack.projectors._io import format_bytes, read_text_with_limit
from ctxpack.projectors.budget import MIN_READABLE_BUDGET

CODE_LANG_MAP: dict[str, str] = {
    ".txt": "text",
    ".yaml": "yaml",
    ".yml": "yaml",
    ".toml": "toml",
    ".py": "python",
    ".sql": "sql",
    ".sh": "bash",
    ".xml": "xml",
}

PY_OUTLINE_RE = re.compile(r"^(?:class|def|async\s+def)\s+[^\n:]+", re.MULTILINE)


def _l3_stub(path: Path, file_size: int, budget_chars: int, code_lang: str) -> ProjectionResult:
    return ProjectionResult(
        summary_note=f"L3 仅存根：预算不足（配额 {budget_chars} 字符），原始体积 {format_bytes(file_size)}",
        body=f"# 文件：{path.name}（{format_bytes(file_size)}）\n# 预算耗尽未展开。",
        code_lang=code_lang,
        fidelity="L3",
        truncated=True,
    )


class TextProjector:
    """[Phase 3] 通用纯文本与源码兜底投影器：支持 L0 全量 / L1 头尾裁剪 / L2 结构大纲 / L3 存根。"""

    extensions: tuple[str, ...] = tuple(CODE_LANG_MAP.keys())

    def project(
        self,
        path: Path,
        budget_chars: int,
        detail: DetailLevel = "auto",
        max_scan_bytes: int = 10 * 1024 * 1024,
        max_cell_chars: int = 120,
    ) -> ProjectionResult:
        del max_cell_chars
        code_lang = CODE_LANG_MAP.get(path.suffix.lower(), "text")
        file_size = path.stat().st_size

        text, oversized, _ = read_text_with_limit(path, max_scan_bytes)
        lines = text.splitlines()
        total_lines = len(lines)

        if detail == "schema":
            if budget_chars < MIN_READABLE_BUDGET:
                return _l3_stub(path, file_size, budget_chars, code_lang)
            if path.suffix.lower() == ".py":
                symbols = PY_OUTLINE_RE.findall(text)[:40]
                outline = "\n".join(symbols) if symbols else "\n".join(lines[:15])
            else:
                outline = "\n".join(lines[:20])
            return ProjectionResult(
                summary_note=f"L2 结构概要：{'至少 ' if oversized else ''}{total_lines:,} 行（{format_bytes(file_size)}）",
                body=outline,
                code_lang=code_lang,
                fidelity="L2",
                truncated=True,
            )

        if not oversized and (detail == "full" or len(text) <= budget_chars):
            return ProjectionResult(
                summary_note=f"L0 全量：共 {total_lines:,} 行（{format_bytes(file_size)}）",
                body=text.rstrip("\n"),
                code_lang=code_lang,
                fidelity="L0",
                truncated=False,
            )

        if detail != "full" and budget_chars < MIN_READABLE_BUDGET:
            return _l3_stub(path, file_size, budget_chars, code_lang)

        if oversized:
            clipped = text[: max(100, budget_chars - 40)].rstrip("\n")
            return ProjectionResult(
                summary_note=f"L1 熔断头部截取：原始 {format_bytes(file_size)}（超出 {format_bytes(max_scan_bytes)} 上限）",
                body=f"{clipped}\n# ... 触发体积熔断，后续内容已省略 ...",
                code_lang=code_lang,
                fidelity="L1",
                truncated=True,
            )

        half_budget = max(80, (budget_chars - 60) // 2)
        head_lines: list[str] = []
        head_chars = 0
        for line in lines:
            if head_chars + len(line) + 1 > half_budget and head_lines:
                break
            head_lines.append(line)
            head_chars += len(line) + 1

        tail_lines: list[str] = []
        tail_chars = 0
        for line in reversed(lines[len(head_lines) :]):
            if tail_chars + len(line) + 1 > half_budget and tail_lines:
                break
            tail_lines.append(line)
            tail_chars += len(line) + 1
        tail_lines.reverse()

        omitted = total_lines - len(head_lines) - len(tail_lines)
        parts = ["\n".join(head_lines)]
        if omitted > 0:
            parts.append(f"# ... 省略 {omitted:,} 行 ...")
        if tail_lines:
            parts.append("\n".join(tail_lines))

        return ProjectionResult(
            summary_note=(
                f"L1 头尾裁剪：原始 {total_lines:,} 行（{format_bytes(file_size)}），"
                f"展示前 {len(head_lines)} 行与后 {len(tail_lines)} 行，已省略 {omitted:,} 行"
            ),
            body="\n".join(parts),
            code_lang=code_lang,
            fidelity="L1",
            truncated=True,
        )
