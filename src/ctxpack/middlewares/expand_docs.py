from collections import deque
from pathlib import Path
import re

from ctxpack.adapters import MarkdownAdapter
from ctxpack.models import ContentUnit, ContextBundle, FidelityLevel, ResourceRef
from ctxpack.protocols import Adapter, Middleware, RunConfig

HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
FENCE_RE = re.compile(r"^[ \t]{0,3}(`{3,}|~{3,})")


def _normalize_heading(text: str) -> str:
    cleaned = re.sub(r"[`*_~]+", "", text).strip().lower()
    return cleaned


def _slugify_heading(text: str) -> str:
    cleaned = _normalize_heading(text)
    return re.sub(r"[^\w\u4e00-\u9fff-]+", "-", cleaned).strip("-")


def slice_markdown_section(content: str, fragment: str) -> tuple[str, bool]:
    """按 #fragment 定位 Markdown 标题并截取到下一个同级或更高级标题之前。"""
    target_norm = _normalize_heading(fragment)
    target_slug = _slugify_heading(fragment)

    lines = content.splitlines()
    in_fence = False
    fence_marker = ""
    start_idx: int | None = None
    start_level = 0
    end_idx = len(lines)

    for idx, line in enumerate(lines):
        fence_match = FENCE_RE.match(line)
        if fence_match:
            marker = fence_match.group(1)
            if not in_fence:
                in_fence = True
                fence_marker = marker[0] * len(marker)
            elif line.lstrip().startswith(fence_marker[0] * len(fence_marker)):
                in_fence = False
                fence_marker = ""
            continue
        if in_fence:
            continue

        h_match = HEADING_RE.match(line)
        if not h_match:
            continue

        level = len(h_match.group(1))
        heading_text = h_match.group(2)

        if start_idx is None:
            if (
                _normalize_heading(heading_text) == target_norm
                or _slugify_heading(heading_text) == target_slug
            ):
                start_idx = idx
                start_level = level
        elif level <= start_level:
            end_idx = idx
            break

    if start_idx is None:
        return content, False
    return "\n".join(lines[start_idx:end_idx]).strip("\n"), True


def _degrade_markdown_to_l1(content: str, budget_chars: int) -> tuple[str, str]:
    """预算不足时提取各级标题大纲与开头摘要，确保防幻觉声明完整。"""
    lines = content.splitlines()
    headings: list[str] = []
    in_fence = False
    for line in lines:
        if FENCE_RE.match(line):
            in_fence = not in_fence
            continue
        if not in_fence and HEADING_RE.match(line):
            headings.append(line.strip())

    toc_block = "\n".join(headings[:20])
    header_part = f"### 文档大纲\n{toc_block}\n\n" if toc_block else ""
    remain = max(80, budget_chars - len(header_part) - 40)
    snippet = content[:remain].rstrip("\n")
    body = f"{header_part}### 开头摘录\n{snippet}\n\n<!-- 已按预算降级为大纲+摘录 -->"
    if len(body) > budget_chars and budget_chars > 60:
        body = body[: budget_chars - 25] + "\n<!-- 超出预算截断 -->"
    note = f"L1 大纲降级：原始 {len(content):,} 字符，超出附录预算（限 {budget_chars:,} 字符），仅保留大纲与开头摘录"
    return body, note


def make_expand_docs_middleware(
    config: RunConfig,
    adapter: Adapter | None = None,
) -> Middleware:
    """[Phase 2] 对 unit.resources 中的 document 引用做 BFS 展开（防环路、支持锚点与预算）。"""
    doc_adapter = adapter or MarkdownAdapter()

    def middleware(bundle: ContextBundle) -> ContextBundle:
        visited: set[tuple[Path, str | None]] = set()
        for unit in bundle.units:
            if unit.source_path is not None:
                visited.add((unit.source_path.resolve(), None))

        used_appendix_chars = sum(len(u.content) for u in bundle.units if u.role != "primary")
        queue: deque[tuple[ResourceRef, int]] = deque()

        for unit in bundle.units:
            for res in unit.resources:
                if res.kind == "document" and (res.is_embed or config.max_doc_depth >= 1):
                    queue.append((res, 1))

        while queue:
            res, depth = queue.popleft()
            key = (res.resolved_path, res.fragment)
            if key in visited:
                continue
            visited.add(key)

            if not res.exists:
                if not res.is_embed:
                    bundle.warnings.append(
                        f"找不到引用文档 '{res.raw_ref}' -> 实际查找路径：{res.resolved_path}"
                    )
                continue

            sub_bundle = doc_adapter.load(res.resolved_path)
            bundle.warnings.extend(sub_bundle.warnings)
            sub_unit = sub_bundle.primary
            if sub_unit is None:
                continue

            doc_content = sub_unit.content
            unit_title = (
                f"{sub_unit.title}#{res.fragment}" if res.fragment else sub_unit.title
            )
            summary_note = ""

            if res.fragment:
                sliced, found = slice_markdown_section(doc_content, res.fragment)
                if found:
                    doc_content = sliced
                    summary_note = f"锚点切片：仅截取 #{res.fragment} 章节"
                else:
                    bundle.warnings.append(
                        f"未找到锚点 '#{res.fragment}'（{res.resolved_path.name}），已降级为整篇展开"
                    )

            remaining = max(0, config.budget.max_appendix_chars - used_appendix_chars)
            fidelity: FidelityLevel = "L0"
            if len(doc_content) > remaining:
                if remaining >= 200:
                    doc_content, summary_note = _degrade_markdown_to_l1(doc_content, remaining)
                    fidelity = "L1"
                else:
                    summary_note = (
                        f"L3 仅存根：原始 {len(doc_content):,} 字符，附录预算已耗尽，未展开正文"
                    )
                    doc_content = f"（文档 `{res.resolved_path.name}` 因超出预算未展开正文）"
                    fidelity = "L3"

            expanded_unit = ContentUnit(
                title=unit_title,
                content=doc_content,
                role="referenced_doc",
                format="markdown",
                source_path=res.resolved_path,
                summary_note=summary_note,
                fidelity=fidelity,
                resources=sub_unit.resources,
            )
            bundle.units.append(expanded_unit)
            used_appendix_chars += len(expanded_unit.content)

            if depth < config.max_doc_depth:
                for child_res in sub_unit.resources:
                    if child_res.kind == "document":
                        queue.append((child_res, depth + 1))

        return bundle

    return middleware
