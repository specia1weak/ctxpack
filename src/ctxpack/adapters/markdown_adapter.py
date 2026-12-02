import html
import re
from pathlib import Path

from markdown_it import MarkdownIt

from ctxpack.models import ContentUnit, ContextBundle, ResourceKind, ResourceRef
from ctxpack.resources import resolve_resource

HTML_IMG_RE = re.compile(r'<img\b[^>]*?\bsrc=["\']([^"\']+)["\']', re.IGNORECASE)
WIKILINK_RE = re.compile(r"(!?)\[\[([^\]\n]+)\]\]")


def _build_parser() -> MarkdownIt:
    parser = MarkdownIt("commonmark")
    # 放行 file:// 等本地协议，由 resources.resolve_resource 统一校验与过滤
    parser.validateLink = lambda _url: True
    return parser


def _normalize_wikilink_target(inner: str, base_dir: Path) -> str:
    target = inner.split("|", 1)[0].strip()
    if not target:
        return ""

    path_part, sep, frag_part = target.partition("#")
    if path_part and Path(path_part).suffix == "":
        exact = (base_dir / path_part).resolve()
        md_fallback = (base_dir / f"{path_part}.md").resolve()
        if not exact.exists() and md_fallback.is_file():
            return f"{path_part}.md{sep}{frag_part}"
    return target


def _extract_raw_refs(content: str, base_dir: Path) -> list[tuple[str, bool]]:
    """从 Markdown AST 提取 (raw_target, is_embed) 列表，天然免疫代码块。"""
    tokens = _build_parser().parse(content)
    refs: list[tuple[str, bool]] = []

    for token in tokens:
        if token.type == "html_block":
            for src in HTML_IMG_RE.findall(token.content):
                refs.append((html.unescape(src), True))
            continue

        if token.type != "inline" or not token.children:
            continue

        for child in token.children:
            if child.type == "image":
                src = child.attrGet("src")
                if src:
                    refs.append((str(src), True))
            elif child.type == "link_open":
                href = child.attrGet("href")
                if href:
                    refs.append((str(href), False))
            elif child.type == "html_inline":
                for src in HTML_IMG_RE.findall(child.content):
                    refs.append((html.unescape(src), True))
            elif child.type == "text" and "[[" in child.content:
                for bang, inner in WIKILINK_RE.findall(child.content):
                    normalized = _normalize_wikilink_target(inner, base_dir)
                    if normalized:
                        refs.append((normalized, bang == "!"))

    return refs


class MarkdownAdapter:
    """[Phase 1] 将本地 Markdown 文件解析为初始 ContextBundle。"""

    extensions: tuple[str, ...] = (".md", ".markdown")

    def load(self, path: Path) -> ContextBundle:
        md_path = path.resolve()
        content = md_path.read_text(encoding="utf-8")

        resources: list[ResourceRef] = []
        warnings: list[str] = []
        seen: set[tuple[ResourceKind, str, str | None]] = set()

        for raw_target, is_embed in _extract_raw_refs(content, md_path.parent):
            res = resolve_resource(raw_target, md_path.parent, is_embed=is_embed)
            if res is None:
                continue

            key = (res.kind, res.raw_ref, res.fragment)
            if key in seen:
                continue
            seen.add(key)

            resources.append(res)
            if not res.exists and (res.kind == "media" or res.is_embed):
                label = "图片" if res.kind == "media" else "嵌入文档"
                warnings.append(f"找不到{label} '{res.raw_ref}' -> 实际查找路径：{res.resolved_path}")

        unit = ContentUnit(
            title=md_path.stem,
            content=content,
            role="primary",
            format="markdown",
            source_path=md_path,
            resources=resources,
        )
        return ContextBundle(
            units=[unit],
            warnings=warnings,
            metadata={"adapter": "markdown"},
        )


def load_markdown(path: Path) -> ContextBundle:
    """便捷函数：加载单个 Markdown 文件为 ContextBundle。"""
    return MarkdownAdapter().load(path)
