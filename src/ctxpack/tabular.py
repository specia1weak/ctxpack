import csv
import io


def format_bytes(size: int) -> str:
    if size < 1024:
        return f"{size} B"
    if size < 1024 * 1024:
        return f"{size / 1024:.1f} KB"
    return f"{size / (1024 * 1024):.1f} MB"


def truncate_cell(value: str, max_chars: int) -> str:
    if max_chars <= 0 or len(value) <= max_chars:
        return value
    if max_chars <= 3:
        return value[:max_chars]
    return f"{value[: max_chars - 3]}..."


def format_csv_rows(rows: list[list[str]], delimiter: str, max_cell_chars: int) -> str:
    buf = io.StringIO(newline="")
    writer = csv.writer(buf, delimiter=delimiter, lineterminator="\n")
    for row in rows:
        writer.writerow([truncate_cell(cell, max_cell_chars) for cell in row])
    return buf.getvalue().rstrip("\n")


def infer_col_type(values: list[str]) -> str:
    non_empty = [v.strip() for v in values if v.strip() != ""]
    if not non_empty:
        return "empty"
    all_int = True
    all_float = True
    for val in non_empty:
        try:
            int(val)
        except ValueError:
            all_int = False
        try:
            float(val)
        except ValueError:
            all_float = False
            break
    if all_int:
        return "int"
    if all_float:
        return "float"
    return "str"


def build_schema_summary(
    header: list[str],
    data_rows: list[list[str]],
    *,
    delimiter: str,
    max_cell_chars: int,
    total_label: str,
) -> str:
    lines = ["| 列名 | 推断类型 | 缺失数 | 唯一值(样本) | 示例值 |", "|---|---|---:|---:|---|"]
    for idx, col_name in enumerate(header):
        col_vals = [row[idx] if idx < len(row) else "" for row in data_rows]
        missing = sum(1 for v in col_vals if v.strip() == "")
        non_empty = [v for v in col_vals if v.strip() != ""]
        col_type = infer_col_type(col_vals)
        unique_cnt = len(set(non_empty))
        sample_vals = ", ".join(truncate_cell(v, 24) for v in list(dict.fromkeys(non_empty))[:3])
        lines.append(
            f"| {truncate_cell(col_name, 32)} | {col_type} | {missing} | {unique_cnt} | {sample_vals or '-'} |"
        )
    sample_block = format_csv_rows([header, *data_rows[:3]], delimiter, max_cell_chars)
    return (
        f"# {total_label}\n"
        + "\n".join(lines)
        + f"\n\n# 前 {min(3, len(data_rows))} 行样本\n{sample_block}"
    )


def sample_middle(rows: list[list[str]], count: int) -> list[list[str]]:
    if count <= 0 or not rows:
        return []
    if len(rows) <= count:
        return rows
    step = len(rows) / count
    return [rows[int(i * step)] for i in range(count)]


def fit_rows_to_budget(
    header: list[str],
    head: list[list[str]],
    middle: list[list[str]],
    tail: list[list[str]],
    total_data: int,
    delimiter: str,
    max_cell_chars: int,
    budget_chars: int,
) -> tuple[str, int, int, int]:
    h, m, t = len(head), len(middle), len(tail)
    while True:
        parts = [format_csv_rows([header, *head[:h]], delimiter, max_cell_chars)]
        omitted = total_data - h - m - t
        if m > 0:
            omitted_before = max(0, (total_data - t - h) // 2)
            parts.append(f"# ... 省略约 {omitted_before} 行（以下为中间抽样 {m} 行） ...")
            parts.append(format_csv_rows(middle[:m], delimiter, max_cell_chars))
            omitted_after = max(0, omitted - omitted_before)
            if omitted_after > 0:
                parts.append(f"# ... 省略约 {omitted_after} 行 ...")
        elif omitted > 0:
            parts.append(f"# ... 省略 {omitted} 行 ...")

        if t > 0:
            parts.append(format_csv_rows(tail[-t:], delimiter, max_cell_chars))

        candidate = "\n".join(parts)
        if len(candidate) <= budget_chars or (h <= 1 and m == 0 and t == 0):
            if len(candidate) > budget_chars and budget_chars > 40:
                candidate = candidate[: budget_chars - 20] + "\n# ... 已按预算截断 ..."
            return candidate, h, m, t

        if m > 0:
            m = 0
        elif t > 1:
            t = max(1, t // 2)
        elif h > 2:
            h = max(2, h // 2)
        else:
            t = 0
            h = 1
