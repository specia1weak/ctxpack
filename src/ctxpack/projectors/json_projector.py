import json
from pathlib import Path
from typing import Any

from ctxpack.models import DetailLevel, ProjectionResult
from ctxpack.projectors._io import format_bytes, read_text_with_limit, truncate_cell
from ctxpack.projectors.budget import MIN_READABLE_BUDGET


def _prune_json_value(value: Any, *, max_items: int, max_str: int, depth: int = 0) -> Any:
    if isinstance(value, str):
        return truncate_cell(value, max_str)
    if isinstance(value, list):
        kept = [
            _prune_json_value(item, max_items=max_items, max_str=max_str, depth=depth + 1)
            for item in value[:max_items]
        ]
        if len(value) > max_items:
            kept.append(f"... (+{len(value) - max_items} items)")
        return kept
    if isinstance(value, dict):
        if depth >= 6:
            return f"<dict with {len(value)} keys>"
        return {
            str(k): _prune_json_value(v, max_items=max_items, max_str=max_str, depth=depth + 1)
            for k, v in value.items()
        }
    return value


def _infer_schema(value: Any, depth: int = 0) -> Any:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, int):
        return "int"
    if isinstance(value, float):
        return "float"
    if isinstance(value, str):
        return "str"
    if isinstance(value, list):
        if not value:
            return "list[empty]"
        if depth >= 4:
            return f"list (len={len(value)})"
        return {"_type": f"list (len={len(value)})", "sample_schema": _infer_schema(value[0], depth + 1)}
    if isinstance(value, dict):
        if depth >= 4:
            return f"dict (keys={len(value)})"
        return {str(k): _infer_schema(v, depth + 1) for k, v in list(value.items())[:30]}
    return type(value).__name__


def _l3_stub(path: Path, file_size: int, budget_chars: int) -> ProjectionResult:
    return ProjectionResult(
        summary_note=f"L3 仅存根：预算不足（配额 {budget_chars} 字符），原始体积 {format_bytes(file_size)}",
        body=f"# 文件：{path.name}（{format_bytes(file_size)}）\n# 预算耗尽未展开，建议使用 `ctx --files` 附带原文件。",
        code_lang="json",
        fidelity="L3",
        truncated=True,
    )


class JsonProjector:
    """[Phase 3] JSON / JSONL 投影器：支持 L0 全量 / L1 结构剪枝 / L2 Schema / L3 存根。"""

    extensions: tuple[str, ...] = (".json", ".jsonl")

    def project(
        self,
        path: Path,
        budget_chars: int,
        detail: DetailLevel = "auto",
        max_scan_bytes: int = 10 * 1024 * 1024,
        max_cell_chars: int = 120,
    ) -> ProjectionResult:
        is_jsonl = path.suffix.lower() == ".jsonl"
        code_lang = "json"
        file_size = path.stat().st_size

        text, oversized, _ = read_text_with_limit(path, max_scan_bytes)

        if is_jsonl:
            return self._project_jsonl(
                path, text, oversized, file_size, budget_chars, detail, max_scan_bytes, max_cell_chars
            )

        if oversized:
            if detail != "full" and budget_chars < MIN_READABLE_BUDGET:
                return _l3_stub(path, file_size, budget_chars)
            snippet = text[: min(len(text), max(300, budget_chars - 60))]
            return ProjectionResult(
                summary_note=f"L1 熔断头部截取：原始 {format_bytes(file_size)}（超出 {format_bytes(max_scan_bytes)} 上限，禁止全树解析）",
                body=f"{snippet}\n// ... 触发体积熔断，剩余内容已省略 ...",
                code_lang=code_lang,
                fidelity="L1",
                truncated=True,
            )

        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            if detail != "full" and len(text) > budget_chars and budget_chars < MIN_READABLE_BUDGET:
                return _l3_stub(path, file_size, budget_chars)
            snippet = text[: min(len(text), budget_chars)]
            return ProjectionResult(
                summary_note=f"L1 原文回退：JSON 解析失败（{exc.msg}），按纯文本展示",
                body=snippet,
                code_lang="text",
                fidelity="L1",
                truncated=len(text) > len(snippet),
            )

        if detail == "schema":
            if budget_chars < MIN_READABLE_BUDGET:
                return _l3_stub(path, file_size, budget_chars)
            schema_obj = _infer_schema(data)
            sample = _prune_json_value(data, max_items=1, max_str=max_cell_chars)
            body = json.dumps({"schema": schema_obj, "sample": sample}, ensure_ascii=False, indent=2)
            return ProjectionResult(
                summary_note=f"L2 Schema 骨架：原始 {format_bytes(file_size)}",
                body=body,
                code_lang=code_lang,
                fidelity="L2",
                truncated=True,
            )

        pretty = json.dumps(data, ensure_ascii=False, indent=2)
        if detail == "full" or len(pretty) <= budget_chars:
            return ProjectionResult(
                summary_note=f"L0 全量：共 {len(pretty):,} 字符（{format_bytes(file_size)}）",
                body=pretty,
                code_lang=code_lang,
                fidelity="L0",
                truncated=False,
            )

        if budget_chars < MIN_READABLE_BUDGET:
            return _l3_stub(path, file_size, budget_chars)

        for max_items in (5, 3, 2, 1):
            pruned = _prune_json_value(data, max_items=max_items, max_str=max_cell_chars)
            candidate = json.dumps(pruned, ensure_ascii=False, indent=2)
            if len(candidate) <= budget_chars:
                return ProjectionResult(
                    summary_note=f"L1 结构剪枝：原始 {format_bytes(file_size)}，数组最多保留 {max_items} 项",
                    body=candidate,
                    code_lang=code_lang,
                    fidelity="L1",
                    truncated=True,
                )

        compact = json.dumps(
            _prune_json_value(data, max_items=1, max_str=min(40, max_cell_chars)),
            ensure_ascii=False,
            indent=2,
        )
        if len(compact) > budget_chars and budget_chars > 40:
            compact = compact[: budget_chars - 30] + "\n// ... 超出预算已截断 ..."
        return ProjectionResult(
            summary_note=f"L1 结构剪枝：原始 {format_bytes(file_size)}，已按 {budget_chars:,} 字符预算压缩",
            body=compact,
            code_lang=code_lang,
            fidelity="L1",
            truncated=True,
        )

    def _project_jsonl(
        self,
        path: Path,
        text: str,
        oversized: bool,
        file_size: int,
        budget_chars: int,
        detail: DetailLevel,
        max_scan_bytes: int,
        max_cell_chars: int,
    ) -> ProjectionResult:
        lines = [line for line in text.splitlines() if line.strip()]
        if not lines:
            return ProjectionResult(
                summary_note="L0 全量：空 JSONL 文件（0 行）",
                body="",
                code_lang="json",
                fidelity="L0",
                truncated=False,
            )

        if detail == "schema":
            if budget_chars < MIN_READABLE_BUDGET:
                return _l3_stub(path, file_size, budget_chars)
            try:
                first_obj = json.loads(lines[0])
                schema = _infer_schema(first_obj)
                sample = _prune_json_value(first_obj, max_items=2, max_str=max_cell_chars)
                body = json.dumps({"record_schema": schema, "first_record": sample}, ensure_ascii=False, indent=2)
            except json.JSONDecodeError:
                body = lines[0][:budget_chars]
            return ProjectionResult(
                summary_note=f"L2 JSONL 骨架：样本基于首条记录（{format_bytes(file_size)}）",
                body=body,
                code_lang="json",
                fidelity="L2",
                truncated=len(lines) > 1 or oversized,
            )

        joined = "\n".join(lines)
        if not oversized and (detail == "full" or len(joined) <= budget_chars):
            return ProjectionResult(
                summary_note=f"L0 全量：共 {len(lines):,} 条记录（{format_bytes(file_size)}）",
                body=joined,
                code_lang="json",
                fidelity="L0",
                truncated=False,
            )

        if detail != "full" and budget_chars < MIN_READABLE_BUDGET:
            return _l3_stub(path, file_size, budget_chars)

        head = lines[:5]
        tail = lines[-3:] if not oversized and len(lines) > 8 else []
        omitted = len(lines) - len(head) - len(tail)
        parts = list(head)
        if omitted > 0:
            parts.append(f"// ... 省略 {omitted:,} 条记录 ...")
        parts.extend(tail)
        body = "\n".join(parts)
        if len(body) > budget_chars and budget_chars > 40:
            body = body[: budget_chars - 25] + "\n// ... 超出预算已截断 ..."

        scope_note = (
            f"超出 {format_bytes(max_scan_bytes)} 熔断上限，仅展示头部样本"
            if oversized
            else f"展示前 {len(head)} 条与后 {len(tail)} 条，已省略 {omitted:,} 条"
        )
        return ProjectionResult(
            summary_note=f"L1 JSONL 抽样：{format_bytes(file_size)}（{scope_note}）",
            body=body,
            code_lang="json",
            fidelity="L1",
            truncated=True,
        )
