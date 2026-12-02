from collections import deque
import csv
import io
from pathlib import Path

from ctxpack.models import DetailLevel, ProjectionResult
from ctxpack.projectors._io import format_bytes, read_text_with_limit
from ctxpack.projectors.budget import MIN_READABLE_BUDGET
from ctxpack.tabular import (
    build_schema_summary,
    fit_rows_to_budget,
    format_csv_rows,
    sample_middle,
)


def _l3_stub(path: Path, file_size: int, budget_chars: int, code_lang: str) -> ProjectionResult:
    return ProjectionResult(
        summary_note=f"L3 仅存根：预算不足（配额 {budget_chars} 字符），原始体积 {format_bytes(file_size)}",
        body=f"# 文件：{path.name}（{format_bytes(file_size)}）\n# 预算耗尽未展开，建议使用 `ctx --files` 附带原文件。",
        code_lang=code_lang,
        fidelity="L3",
        truncated=True,
    )


class CsvProjector:
    """[Phase 3] CSV/TSV 投影器：支持 L0 全量 / L1 结构抽样 / L2 列画像 / L3 存根与体积熔断。"""

    extensions: tuple[str, ...] = (".csv", ".tsv")

    def project(
        self,
        path: Path,
        budget_chars: int,
        detail: DetailLevel = "auto",
        max_scan_bytes: int = 10 * 1024 * 1024,
        max_cell_chars: int = 120,
    ) -> ProjectionResult:
        delimiter = "\t" if path.suffix.lower() == ".tsv" else ","
        code_lang = "tsv" if delimiter == "\t" else "csv"
        file_size = path.stat().st_size

        text, oversized, _ = read_text_with_limit(path, max_scan_bytes)
        reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter)

        if oversized:
            if detail != "full" and budget_chars < MIN_READABLE_BUDGET:
                return _l3_stub(path, file_size, budget_chars, code_lang)
            head_limit = 20
            sampled_rows: list[list[str]] = []
            for row in reader:
                sampled_rows.append(row)
                if len(sampled_rows) >= head_limit + 1:
                    break
            if not sampled_rows:
                return ProjectionResult(
                    summary_note=f"L3 空文件或不可解析（{format_bytes(file_size)}）",
                    body="",
                    code_lang=code_lang,
                    fidelity="L3",
                    truncated=True,
                )
            header = sampled_rows[0]
            data_head = sampled_rows[1:]
            if detail == "schema":
                body = build_schema_summary(
                    header,
                    data_head,
                    delimiter=delimiter,
                    max_cell_chars=max_cell_chars,
                    total_label=f"前 {len(data_head)} 行样本列画像（触发 {format_bytes(max_scan_bytes)} 熔断）",
                )
                return ProjectionResult(
                    summary_note=f"L2 熔断画像：原始 {format_bytes(file_size)}（超出全扫上限，仅基于头部 {len(data_head)} 行生成）",
                    body=body,
                    code_lang="markdown",
                    fidelity="L2",
                    truncated=True,
                )
            body = format_csv_rows([header, *data_head], delimiter, max_cell_chars)
            if len(body) > budget_chars and budget_chars > 40:
                body = body[: budget_chars - 20] + "\n# ... 已按预算截断 ..."
            return ProjectionResult(
                summary_note=f"L1 熔断头部抽样：原始 {format_bytes(file_size)}（超出 {format_bytes(max_scan_bytes)} 上限，仅读取前 {len(data_head)} 行）",
                body=body,
                code_lang=code_lang,
                fidelity="L1",
                truncated=True,
            )

        all_rows = list(reader)
        if not all_rows:
            return ProjectionResult(
                summary_note="L0 全量：空文件（0 行）",
                body="",
                code_lang=code_lang,
                fidelity="L0",
                truncated=False,
            )

        header = all_rows[0]
        data_rows = all_rows[1:]
        total_data = len(data_rows)
        col_count = len(header)

        if detail == "schema":
            if budget_chars < MIN_READABLE_BUDGET:
                return _l3_stub(path, file_size, budget_chars, code_lang)
            body = build_schema_summary(
                header,
                data_rows,
                delimiter=delimiter,
                max_cell_chars=max_cell_chars,
                total_label=f"共 {total_data:,} 行 × {col_count} 列（{format_bytes(file_size)}）",
            )
            return ProjectionResult(
                summary_note=f"L2 列画像：原始 {total_data:,} 行 × {col_count} 列（{format_bytes(file_size)}）",
                body=body,
                code_lang="markdown",
                fidelity="L2",
                truncated=total_data > 3,
            )

        full_text = format_csv_rows(all_rows, delimiter, max_cell_chars if detail != "full" else 0)
        if detail == "full" or (len(full_text) <= budget_chars and total_data <= 100):
            return ProjectionResult(
                summary_note=f"L0 全量：共 {total_data:,} 行 × {col_count} 列（{format_bytes(file_size)}）",
                body=full_text,
                code_lang=code_lang,
                fidelity="L0",
                truncated=False,
            )

        if budget_chars < MIN_READABLE_BUDGET:
            return _l3_stub(path, file_size, budget_chars, code_lang)

        head_n = min(15, total_data)
        tail_n = min(5, max(0, total_data - head_n))
        mid_pool = data_rows[head_n : total_data - tail_n] if tail_n > 0 else data_rows[head_n:]
        mid_n = min(5, len(mid_pool))
        head = data_rows[:head_n]
        middle = sample_middle(mid_pool, mid_n)
        tail = list(deque(data_rows[total_data - tail_n :], maxlen=tail_n)) if tail_n > 0 else []

        body, used_h, used_m, used_t = fit_rows_to_budget(
            header,
            head,
            middle,
            tail,
            total_data,
            delimiter,
            max_cell_chars,
            budget_chars,
        )
        omitted = total_data - used_h - used_m - used_t
        mid_desc = f" + 中间抽样 {used_m}" if used_m else ""
        tail_desc = f" + 后 {used_t}" if used_t else ""
        return ProjectionResult(
            summary_note=(
                f"L1 结构抽样 | 原始 {total_data:,} 行 × {col_count} 列（{format_bytes(file_size)}） | "
                f"仅展示前 {used_h}{mid_desc}{tail_desc} 行，已省略 {omitted:,} 行，不可用于精确加总"
            ),
            body=body,
            code_lang=code_lang,
            fidelity="L1",
            truncated=True,
        )
