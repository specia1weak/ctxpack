from collections import Counter
from pathlib import Path
import re

from ctxpack.models import DetailLevel, ProjectionResult
from ctxpack.projectors._io import format_bytes, read_text_with_limit
from ctxpack.projectors.budget import MIN_READABLE_BUDGET

ERROR_LINE_RE = re.compile(r"\b(ERROR|FATAL|CRITICAL|WARN|WARNING|Exception|Traceback)\b")
LEVEL_RE = re.compile(r"\b(DEBUG|INFO|WARN|WARNING|ERROR|FATAL|CRITICAL)\b")


def _l3_stub(path: Path, file_size: int, budget_chars: int) -> ProjectionResult:
    return ProjectionResult(
        summary_note=f"L3 仅存根：预算不足（配额 {budget_chars} 字符），原始体积 {format_bytes(file_size)}",
        body=f"# 日志文件：{path.name}（{format_bytes(file_size)}）\n# 预算耗尽未展开。",
        code_lang="log",
        fidelity="L3",
        truncated=True,
    )


class LogProjector:
    """[Phase 3] 日志投影器：保留启动头部 + 关键异常去重聚合 + 最新尾部。"""

    extensions: tuple[str, ...] = (".log",)

    def project(
        self,
        path: Path,
        budget_chars: int,
        detail: DetailLevel = "auto",
        max_scan_bytes: int = 10 * 1024 * 1024,
        max_cell_chars: int = 120,
    ) -> ProjectionResult:
        del max_cell_chars
        file_size = path.stat().st_size

        text, oversized, _ = read_text_with_limit(path, max_scan_bytes)
        lines = text.splitlines()
        total_lines = len(lines)

        if detail == "schema":
            if budget_chars < MIN_READABLE_BUDGET:
                return _l3_stub(path, file_size, budget_chars)
            level_counts = Counter(m.group(1) for line in lines if (m := LEVEL_RE.search(line)))
            err_lines = [line.strip() for line in lines if ERROR_LINE_RE.search(line)]
            top_errors = Counter(err_lines).most_common(5)
            summary_lines = [
                f"行数：{'至少 ' if oversized else ''}{total_lines:,} 行（{format_bytes(file_size)}）",
                f"级别频次：{dict(level_counts) or '未识别标准日志级别'}",
                "Top 异常/告警：",
                *(f"  [{cnt}x] {msg}" for msg, cnt in top_errors),
            ]
            return ProjectionResult(
                summary_note=f"L2 日志画像：{format_bytes(file_size)}，异常行 {len(err_lines)} 条",
                body="\n".join(summary_lines),
                code_lang="text",
                fidelity="L2",
                truncated=True,
            )

        if not oversized and (detail == "full" or len(text) <= budget_chars):
            return ProjectionResult(
                summary_note=f"L0 全量：共 {total_lines:,} 行（{format_bytes(file_size)}）",
                body=text.rstrip("\n"),
                code_lang="log",
                fidelity="L0",
                truncated=False,
            )

        if detail != "full" and budget_chars < MIN_READABLE_BUDGET:
            return _l3_stub(path, file_size, budget_chars)

        head = lines[:15]
        tail = lines[-20:] if not oversized and total_lines > 35 else []
        mid_start = len(head)
        mid_end = total_lines - len(tail)
        middle_errors = list(
            dict.fromkeys(line for line in lines[mid_start:mid_end] if ERROR_LINE_RE.search(line))
        )[:15]

        sections = ["\n".join(head)]
        if middle_errors:
            sections.append(f"# ... 中间提取 {len(middle_errors)} 条去重异常/告警行 ...")
            sections.append("\n".join(middle_errors))
        elif total_lines > len(head) + len(tail):
            sections.append(f"# ... 省略 {total_lines - len(head) - len(tail):,} 行 ...")

        if tail:
            sections.append("# ... 最新尾部日志 ...")
            sections.append("\n".join(tail))

        body = "\n".join(sections)
        if len(body) > budget_chars and budget_chars > 40:
            body = body[: budget_chars - 25] + "\n# ... 超出预算已截断 ..."

        return ProjectionResult(
            summary_note=(
                f"L1 日志关键段提取：原始 {format_bytes(file_size)}"
                f"{'（触发体积熔断，仅扫头部）' if oversized else f'（共 {total_lines:,} 行）'}"
            ),
            body=body,
            code_lang="log",
            fidelity="L1",
            truncated=True,
        )
