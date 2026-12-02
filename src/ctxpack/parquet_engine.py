from datetime import date, datetime, time
from pathlib import Path
from typing import Any

import pyarrow.parquet as pq

from ctxpack.budget import MIN_READABLE_BUDGET
from ctxpack.models import DetailLevel, ProjectionResult
from ctxpack.tabular import fit_rows_to_budget, format_bytes, format_csv_rows, truncate_cell


def _format_arrow_val(val: Any) -> str:
    if val is None:
        return ""
    if isinstance(val, bool):
        return "TRUE" if val else "FALSE"
    if isinstance(val, datetime):
        return val.isoformat(sep=" ", timespec="seconds")
    if isinstance(val, (date, time)):
        return val.isoformat()
    if isinstance(val, bytes):
        return f"<bytes:{len(val)}>"
    return str(val).replace("\r\n", "\n").replace("\r", "\n")


def _rows_from_table(table: Any, col_names: list[str]) -> list[list[str]]:
    py_dict = table.to_pydict()
    num_rows = table.num_rows
    rows: list[list[str]] = []
    for i in range(num_rows):
        rows.append([_format_arrow_val(py_dict[col][i]) for col in col_names])
    return rows


def _build_parquet_schema_table(pf: pq.ParquetFile, sample_rows: list[list[str]], max_cell_chars: int) -> str:
    schema = pf.schema_arrow
    num_rows = pf.metadata.num_rows
    lines = [
        f"# Parquet Schema：{num_rows:,} 行 × {len(schema)} 列（{pf.num_row_groups} RowGroups）",
        "| 列名 | Arrow 类型 | 可空 | 示例值 |",
        "|---|---|---:|---|",
    ]
    for col_idx, field in enumerate(schema):
        samples = [
            truncate_cell(row[col_idx], 24)
            for row in sample_rows[:3]
            if col_idx < len(row) and row[col_idx] != ""
        ]
        nullable = "是" if field.nullable else "否"
        lines.append(
            f"| {truncate_cell(field.name, 32)} | {field.type} | {nullable} | {', '.join(samples) or '-'} |"
        )
    if sample_rows:
        sample_csv = format_csv_rows([list(schema.names), *sample_rows[:3]], ",", max_cell_chars)
        lines.append(f"\n# 前 {min(3, len(sample_rows))} 行样本\n```csv\n{sample_csv}\n```")
    return "\n".join(lines)


def project_parquet(
    path: Path,
    budget_chars: int,
    *,
    detail: DetailLevel = "auto",
    max_scan_bytes: int = 10 * 1024 * 1024,
    max_cell_chars: int = 120,
) -> ProjectionResult:
    """
    通过 pyarrow.parquet.ParquetFile 读取列式 Footer 与首尾 RowGroup：
    在零全表加载的前提下输出 L0 全量 / L1 头尾抽样 / L2 Arrow Schema 画像 / L3 存根。
    """
    file_size = path.stat().st_size
    try:
        pf = pq.ParquetFile(path)
    except Exception as exc:
        raise ValueError(f"无法解析 Parquet 文件 '{path.name}'：{exc}") from exc

    meta = pf.metadata
    num_rows = meta.num_rows
    num_row_groups = pf.num_row_groups
    schema = pf.schema_arrow
    col_names = list(schema.names)
    col_count = len(col_names)

    if detail != "full" and budget_chars < MIN_READABLE_BUDGET:
        col_preview = ", ".join(col_names[:10]) + (f", ... (+{col_count - 10})" if col_count > 10 else "")
        return ProjectionResult(
            summary_note=f"L3 仅存根：预算不足（配额 {budget_chars} 字符），原始 {num_rows:,} 行 × {col_count} 列（{format_bytes(file_size)}）",
            body=f"# Parquet：{path.name}（{num_rows:,} 行 × {col_count} 列，{format_bytes(file_size)}）\n# 列：{col_preview}",
            code_lang="csv",
            fidelity="L3",
            truncated=True,
        )

    if num_rows == 0 or num_row_groups == 0:
        if detail == "schema":
            return ProjectionResult(
                summary_note=f"L2 Parquet Schema：0 行 × {col_count} 列（{format_bytes(file_size)}）",
                body=_build_parquet_schema_table(pf, [], max_cell_chars),
                code_lang="markdown",
                fidelity="L2",
                truncated=False,
            )
        header_csv = format_csv_rows([col_names], ",", max_cell_chars) if col_names else ""
        return ProjectionResult(
            summary_note=f"L0 空 Parquet：0 行 × {col_count} 列（{format_bytes(file_size)}）",
            body=header_csv,
            code_lang="csv",
            fidelity="L0",
            truncated=False,
        )

    if detail == "schema":
        head_tbl = pf.read_row_group(0).slice(0, 3)
        sample_rows = _rows_from_table(head_tbl, col_names)
        return ProjectionResult(
            summary_note=f"L2 Parquet Schema：原始 {num_rows:,} 行 × {col_count} 列（{format_bytes(file_size)}）",
            body=_build_parquet_schema_table(pf, sample_rows, max_cell_chars),
            code_lang="markdown",
            fidelity="L2",
            truncated=num_rows > 3,
        )

    # 仅在体量可控时才允许全量读取（L0）
    can_try_full = file_size <= max_scan_bytes and (detail == "full" or num_rows <= 100)
    if can_try_full:
        full_tbl = pf.read()
        all_data = _rows_from_table(full_tbl, col_names)
        full_csv = format_csv_rows(
            [col_names, *all_data],
            ",",
            max_cell_chars if detail != "full" else 0,
        )
        if detail == "full" or len(full_csv) <= budget_chars:
            return ProjectionResult(
                summary_note=f"L0 全量：共 {num_rows:,} 行 × {col_count} 列（{format_bytes(file_size)}）",
                body=full_csv,
                code_lang="csv",
                fidelity="L0",
                truncated=False,
            )

    # L1 抽样：只读取首尾 RowGroup，避免扫描中间大块数据
    head_n = min(15, num_rows)
    first_rg = pf.read_row_group(0)
    head_rows = _rows_from_table(first_rg.slice(0, head_n), col_names)

    tail_n = min(5, max(0, num_rows - len(head_rows)))
    tail_rows: list[list[str]] = []
    if tail_n > 0:
        last_rg = first_rg if num_row_groups == 1 else pf.read_row_group(num_row_groups - 1)
        if last_rg.num_rows > 0:
            take = min(tail_n, last_rg.num_rows)
            offset = max(0, last_rg.num_rows - take)
            tail_rows = _rows_from_table(last_rg.slice(offset, take), col_names)

    body, used_h, _, used_t = fit_rows_to_budget(
        col_names,
        head_rows,
        [],
        tail_rows,
        num_rows,
        ",",
        max_cell_chars,
        budget_chars,
    )
    omitted = num_rows - used_h - used_t
    tail_desc = f" + 后 {used_t}" if used_t else ""
    return ProjectionResult(
        summary_note=(
            f"L1 Parquet 抽样 | 原始 {num_rows:,} 行 × {col_count} 列（{num_row_groups} RowGroups，{format_bytes(file_size)}） | "
            f"仅展示前 {used_h}{tail_desc} 行，已省略 {omitted:,} 行，不可用于精确加总"
        ),
        body=body,
        code_lang="csv",
        fidelity="L1",
        truncated=True,
    )
