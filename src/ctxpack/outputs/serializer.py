import re

from ctxpack.models import ContentUnit, ContextBundle


def _fence_for_content(text: str) -> str:
    """计算不会被正文反引号击穿的动态围栏长度（至少 3 个反引号）。"""
    max_run = max((len(match) for match in re.findall(r"`+", text)), default=0)
    return "`" * max(3, max_run + 1)


def format_unit(unit: ContentUnit) -> str:
    body = unit.content.rstrip("\n")
    note = f"> {unit.summary_note}" if unit.summary_note else ""

    if unit.role == "primary":
        return f"{note}\n\n{body}".strip() if note else body

    if unit.role == "referenced_doc":
        parts = [f"## 附录（引用文档）：{unit.title}"]
        if note:
            parts.append(note)
        if body:
            parts.append(body)
        return "\n\n".join(parts)

    parts = [f"### {unit.title}"]
    if note:
        parts.append(note)
    if body:
        fence = _fence_for_content(body)
        parts.append(f"{fence}{unit.code_lang}\n{body}\n{fence}")
    return "\n\n".join(parts)


def serialize(bundle: ContextBundle) -> str:
    """将 ContextBundle 序列化为边界清晰的纯文本 / Markdown。"""
    if not bundle.units:
        return ""

    if len(bundle.units) == 1 and not bundle.units[0].summary_note:
        return bundle.units[0].content

    return "\n\n---\n\n".join(format_unit(unit) for unit in bundle.units)
