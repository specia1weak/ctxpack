from collections import deque
from dataclasses import dataclass
from datetime import date, datetime, time
from pathlib import Path
from typing import Any

import openpyxl

from ctxpack.budget import MIN_READABLE_BUDGET, allocate_budgets
from ctxpack.models import DetailLevel, FidelityLevel, ProjectionResult
from ctxpack.tabular import (
    build_schema_summary,
    fit_rows_to_budget,
    format_bytes,
    format_csv_rows,
    sample_middle,
)

OVERSIZED_ROW_LIMIT = 30


@dataclass(frozen=True)
class _SheetData:
    name: str
    index_1based: int
    visible: bool
    header: list[str]
    data_rows: list[list[str]]
    col_count: int
    oversized: bool

    @property
    def is_empty(self) -> bool:
        return not self.header and not self.data_rows

    @property
    def row_count(self) -> int:
        return len(self.data_rows)


def _format_cell_value(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, datetime):
        if value.hour == 0 and value.minute == 0 and value.second == 0 and value.microsecond == 0:
            return value.date().isoformat()
        return value.isoformat(sep=" ", timespec="seconds")
    if isinstance(value, (date, time)):
        return value.isoformat()
    text = str(value)
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _trim_row(raw_row: tuple[Any, ...]) -> list[str]:
    cells = [_format_cell_value(v) for v in raw_row]
    while cells and cells[-1] == "":
        cells.pop()
    return cells


def resolve_sheet_selection(
    sheet_names: list[str],
    sheet_states: dict[str, str],
    sheet_spec: str | None,
) -> tuple[list[str], list[str]]:
    """
    Sheet 选择策略（名称精确/容错优先 -> 纯正整数回退 1-based 下标，支持逗号多选）。
    未传 sheet_spec 时默认选取全部可见 Sheet。
    """
    if not sheet_spec or not sheet_spec.strip():
        visible = [name for name in sheet_names if sheet_states.get(name, "visible") == "visible"]
        return (visible if visible else list(sheet_names)), []

    lower_lookup = {name.strip().lower(): name for name in sheet_names}
    selected: list[str] = []
    notes: list[str] = []
    seen: set[str] = set()

    for raw_token in sheet_spec.split(","):
        token = raw_token.strip()
        if not token:
            continue

        matched: str | None = None
        if token in sheet_names:
            matched = token
        elif token.lower() in lower_lookup:
            matched = lower_lookup[token.lower()]
        elif token.isdigit():
            idx = int(token)
            if 1 <= idx <= len(sheet_names):
                matched = sheet_names[idx - 1]
                notes.append(f"已按序号 #{idx} 定位到「{matched}」")

        if matched is None:
            available = ", ".join(f"[{i}] {n}" for i, n in enumerate(sheet_names, start=1))
            raise ValueError(f"找不到 Sheet '{token}'。可用 Sheet：{available}")

        if matched not in seen:
            seen.add(matched)
            selected.append(matched)

    return selected, notes


def _read_sheet_rows(ws: Any, *, name: str, index_1based: int, visible: bool, oversized: bool) -> _SheetData:
    non_empty_rows: list[list[str]] = []
    row_cap = OVERSIZED_ROW_LIMIT + 1 if oversized else None

    for raw_row in ws.iter_rows(values_only=True):
        trimmed = _trim_row(raw_row)
        if not trimmed or all(c == "" for c in trimmed):
            continue
        non_empty_rows.append(trimmed)
        if row_cap is not None and len(non_empty_rows) >= row_cap:
            break

    if not non_empty_rows:
        return _SheetData(
            name=name,
            index_1based=index_1based,
            visible=visible,
            header=[],
            data_rows=[],
            col_count=0,
            oversized=oversized,
        )

    header = non_empty_rows[0]
    data_rows = non_empty_rows[1:]
    col_count = max(len(header), *(len(r) for r in data_rows)) if data_rows else len(header)
    return _SheetData(
        name=name,
        index_1based=index_1based,
        visible=visible,
        header=header,
        data_rows=data_rows,
        col_count=col_count,
        oversized=oversized,
    )


def _render_single_sheet(
    sheet: _SheetData,
    budget_chars: int,
    *,
    detail: DetailLevel,
    max_cell_chars: int,
    max_scan_bytes: int,
) -> tuple[str, FidelityLevel, bool]:
    if sheet.oversized:
        if detail != "full" and budget_chars < MIN_READABLE_BUDGET:
            body = f"（体积超出 {format_bytes(max_scan_bytes)} 熔断上限且预算不足，未展开；可用 `--sheet {sheet.index_1based}` 单独查看）"
            return body, "L3", True
        if detail == "schema":
            schema_md = build_schema_summary(
                sheet.header,
                sheet.data_rows,
                delimiter=",",
                max_cell_chars=max_cell_chars,
                total_label=f"Sheet `{sheet.name}` 前 {sheet.row_count} 行熔断画像",
            )
            return schema_md, "L2", True
        csv_text = format_csv_rows([sheet.header, *sheet.data_rows], ",", max_cell_chars)
        if len(csv_text) > budget_chars and budget_chars > 40:
            csv_text = csv_text[: budget_chars - 20] + "\n# ... 已按预算截断 ..."
        return (
            f"> L1 熔断头部抽样：工作簿体积超出 {format_bytes(max_scan_bytes)} 上限，仅读取前 {sheet.row_count} 行\n\n"
            f"```csv\n{csv_text}\n```",
            "L1",
            True,
        )

    if detail == "schema":
        if budget_chars < MIN_READABLE_BUDGET:
            return (
                f"（预算不足未生成列画像，共 {sheet.row_count:,} 行 × {sheet.col_count} 列；可用 `--sheet {sheet.index_1based}` 单独查看）",
                "L3",
                True,
            )
        schema_md = build_schema_summary(
            sheet.header,
            sheet.data_rows,
            delimiter=",",
            max_cell_chars=max_cell_chars,
            total_label=f"Sheet `{sheet.name}`：{sheet.row_count:,} 行 × {sheet.col_count} 列",
        )
        return schema_md, "L2", sheet.row_count > 3

    full_csv = format_csv_rows(
        [sheet.header, *sheet.data_rows],
        ",",
        max_cell_chars if detail != "full" else 0,
    )
    if detail == "full" or (len(full_csv) <= budget_chars and sheet.row_count <= 100):
        return f"```csv\n{full_csv}\n```", "L0", False

    if budget_chars < MIN_READABLE_BUDGET:
        return (
            f"（配额不足未展开，共 {sheet.row_count:,} 行 × {sheet.col_count} 列；可用 `--sheet {sheet.index_1based}` 单独查看）",
            "L3",
            True,
        )

    head_n = min(15, sheet.row_count)
    tail_n = min(5, max(0, sheet.row_count - head_n))
    mid_pool = sheet.data_rows[head_n : sheet.row_count - tail_n] if tail_n > 0 else sheet.data_rows[head_n:]
    mid_n = min(5, len(mid_pool))
    head = sheet.data_rows[:head_n]
    middle = sample_middle(mid_pool, mid_n)
    tail = list(deque(sheet.data_rows[sheet.row_count - tail_n :], maxlen=tail_n)) if tail_n > 0 else []

    body, used_h, used_m, used_t = fit_rows_to_budget(
        sheet.header,
        head,
        middle,
        tail,
        sheet.row_count,
        ",",
        max_cell_chars,
        max(80, budget_chars - 90),
    )
    omitted = sheet.row_count - used_h - used_m - used_t
    mid_desc = f" + 中间抽样 {used_m}" if used_m else ""
    tail_desc = f" + 后 {used_t}" if used_t else ""
    note = (
        f"> L1 结构抽样：原始 {sheet.row_count:,} 行 × {sheet.col_count} 列，"
        f"仅展示前 {used_h}{mid_desc}{tail_desc} 行（已省略 {omitted:,} 行，不可用于精确加总）"
    )
    return f"{note}\n\n```csv\n{body}\n```", "L1", True


def project_xlsx(
    path: Path,
    budget_chars: int,
    *,
    detail: DetailLevel = "auto",
    max_scan_bytes: int = 10 * 1024 * 1024,
    max_cell_chars: int = 120,
    sheet: str | None = None,
) -> ProjectionResult:
    """将 .xlsx 工作簿按目录总览 + Sheet 间二次注水投影为结构化 Markdown。"""
    file_size = path.stat().st_size
    oversized = file_size > max_scan_bytes

    try:
        wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    except Exception as exc:
        raise ValueError(f"无法解析 Excel 文件 '{path.name}'：{exc}") from exc

    try:
        sheet_names = list(wb.sheetnames)
        if not sheet_names:
            return ProjectionResult(
                summary_note="L0 空工作簿（0 个 Sheet）",
                body="（工作簿不含任何 Sheet）",
                code_lang="markdown",
                fidelity="L0",
                truncated=False,
            )

        sheet_states = {
            name: getattr(wb[name], "sheet_state", "visible")
            for name in sheet_names
        }
        selected_names, selection_notes = resolve_sheet_selection(sheet_names, sheet_states, sheet)
        selected_set = set(selected_names)

        scanned_by_name: dict[str, _SheetData] = {}
        for idx, name in enumerate(sheet_names, start=1):
            if name not in selected_set:
                continue
            scanned_by_name[name] = _read_sheet_rows(
                wb[name],
                name=name,
                index_1based=idx,
                visible=(sheet_states.get(name, "visible") == "visible"),
                oversized=oversized,
            )
    finally:
        wb.close()

    inventory_items: list[str] = []
    for idx, name in enumerate(sheet_names, start=1):
        if name in scanned_by_name:
            sd = scanned_by_name[name]
            if sd.is_empty:
                inventory_items.append(f"[{idx}] {name}(空)")
            elif sd.oversized:
                inventory_items.append(f"[{idx}] {name}(熔断仅读前{sd.row_count}行×{sd.col_count}列)")
            else:
                inventory_items.append(f"[{idx}] {name}({sd.row_count:,}行×{sd.col_count}列)")
        else:
            state = sheet_states.get(name, "visible")
            reason = "隐藏已跳过" if state != "visible" else "未选已跳过"
            inventory_items.append(f"[{idx}] {name}({reason})")

    inventory_line = f"**工作簿目录（共 {len(sheet_names)} 个 Sheet）**：" + " · ".join(inventory_items)
    note_prefix = "；".join(selection_notes) + "\n\n" if selection_notes else ""

    selected_sheets = [scanned_by_name[name] for name in selected_names]
    non_empty = [sd for sd in selected_sheets if not sd.is_empty]

    if detail != "full" and budget_chars < MIN_READABLE_BUDGET:
        return ProjectionResult(
            summary_note=f"L3 仅存根：预算不足（配额 {budget_chars} 字符），共 {len(sheet_names)} 个 Sheet（{format_bytes(file_size)}）",
            body=f"{note_prefix}{inventory_line}\n\n> 预算耗尽未展开正文；可用 `--sheet <序号或名称>` 单独查看，或 `--files` 附带原文件。",
            code_lang="markdown",
            fidelity="L3",
            truncated=True,
        )

    if not non_empty:
        return ProjectionResult(
            summary_note=f"L0 空表：选中的 {len(selected_sheets)} 个 Sheet 均无数据（{format_bytes(file_size)}）",
            body=f"{note_prefix}{inventory_line}",
            code_lang="markdown",
            fidelity="L0",
            truncated=False,
        )

    sheet_budget_total = max(0, budget_chars - len(inventory_line) - len(note_prefix) - 80)

    if detail == "full":
        sheet_budgets = [sheet_budget_total] * len(non_empty)
    else:
        demands: list[int] = []
        min_demand = 1_500 if detail == "schema" else 0
        for sd in non_empty:
            if sd.oversized:
                est = 50_000
            else:
                est = len(format_csv_rows([sd.header, *sd.data_rows], ",", max_cell_chars)) + 80
            demands.append(max(est, min_demand))
        sheet_budgets = allocate_budgets(demands, sheet_budget_total)

    rendered_sections: list[str] = []
    fidelities: list[FidelityLevel] = []
    any_truncated = len(selected_names) < len(sheet_names)

    for sd, s_budget in zip(non_empty, sheet_budgets, strict=True):
        section_body, s_fidelity, s_trunc = _render_single_sheet(
            sd,
            s_budget,
            detail=detail,
            max_cell_chars=max_cell_chars,
            max_scan_bytes=max_scan_bytes,
        )
        fidelities.append(s_fidelity)
        any_truncated = any_truncated or s_trunc
        dim_label = (
            f"熔断前 {sd.row_count} 行 × {sd.col_count} 列"
            if sd.oversized
            else f"{sd.row_count:,} 行 × {sd.col_count} 列"
        )
        rendered_sections.append(f"#### Sheet [{sd.index_1based}]：{sd.name}（{dim_label}）\n\n{section_body}")

    if all(f == "L0" for f in fidelities) and not oversized:
        overall_fidelity: FidelityLevel = "L0"
    elif all(f == "L3" for f in fidelities):
        overall_fidelity = "L3"
    elif detail == "schema" and any(f == "L2" for f in fidelities):
        overall_fidelity = "L2"
    else:
        overall_fidelity = "L1"

    l0_cnt = sum(1 for f in fidelities if f == "L0")
    l1_cnt = sum(1 for f in fidelities if f == "L1")
    l2_cnt = sum(1 for f in fidelities if f == "L2")
    l3_cnt = sum(1 for f in fidelities if f == "L3")
    dist_parts = []
    if l0_cnt:
        dist_parts.append(f"L0全量 {l0_cnt}")
    if l1_cnt:
        dist_parts.append(f"L1抽样 {l1_cnt}")
    if l2_cnt:
        dist_parts.append(f"L2画像 {l2_cnt}")
    if l3_cnt:
        dist_parts.append(f"L3存根 {l3_cnt}")

    summary_note = (
        f"{overall_fidelity} 工作簿投影（{format_bytes(file_size)}） | "
        f"共 {len(sheet_names)} 个 Sheet，已处理 {len(non_empty)} 个非空表（{', '.join(dist_parts)}）"
    )
    if selection_notes:
        summary_note += f" | {'；'.join(selection_notes)}"

    full_body = f"{note_prefix}{inventory_line}\n\n" + "\n\n".join(rendered_sections)
    return ProjectionResult(
        summary_note=summary_note,
        body=full_body,
        code_lang="markdown",
        fidelity=overall_fidelity,
        truncated=any_truncated,
    )
