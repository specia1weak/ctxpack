import base64
import html
import mimetypes
import re
import subprocess
import tempfile
from pathlib import Path
from urllib.parse import unquote

import markdown

from ctxpack.browser import find_chrome
from ctxpack.models import ContentUnit, ContextBundle, DeliveryResult
from ctxpack.outputs.artifacts import resolve_artifact_path
from ctxpack.outputs.clipboard import copy_file

WIKILINK_EMBED_RE = re.compile(r"!\[\[([^\]\n]+)\]\]")
FENCE_OR_CODE_RE = re.compile(
    r"(?m)^[ \t]{0,3}(`{3,}|~{3,})[^\n]*\n[\s\S]*?(?:^[ \t]{0,3}\1[ \t]*$|\Z)|(`+)[^`\n]*?\2"
)

HTML_TEMPLATE = """<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<style>
  @page { margin: 10mm; }
  body {
    font-family: -apple-system, BlinkMacSystemFont, "PingFang SC", "Helvetica Neue", sans-serif;
    font-size: 13px;
    line-height: 1.55;
    color: #111;
  }
  pre {
    background: #f5f5f5;
    padding: 10px;
    border-radius: 4px;
    white-space: pre-wrap;
    word-break: break-word;
    font-size: 12px;
    break-inside: avoid;
  }
  code { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; }
  table { border-collapse: collapse; width: 100%; margin: 10px 0; font-size: 12px; break-inside: avoid; }
  th, td { border: 1px solid #ccc; padding: 6px 8px; text-align: left; }
  img { max-width: 100%; height: auto; display: block; margin: 8px 0; break-inside: avoid; }
  hr.unit-sep { border: none; border-top: 1px solid #ddd; margin: 18px 0; }
  .summary-note {
    background: #f8f9fa;
    border-left: 3px solid #888;
    padding: 6px 10px;
    color: #444;
    font-size: 12px;
    margin: 8px 0;
  }
</style>
</head>
<body>
{body}
</body>
</html>
"""


def _find_chrome() -> str:
    return find_chrome()


def _build_unit_image_lookup(unit: ContentUnit) -> dict[str, Path]:
    lookup: dict[str, Path] = {}
    for res in unit.resources:
        if res.kind == "media" and res.exists:
            lookup[res.raw_ref] = res.resolved_path
            lookup[unquote(res.raw_ref)] = res.resolved_path
    return lookup


def _expand_wikilink_media(md_text: str, lookup: dict[str, Path]) -> str:
    """在非代码区域将已解析的 ![[img.png]] 转为标准 Markdown 图片语法供 HTML 渲染。"""
    if not lookup or "![[" not in md_text:
        return md_text

    def replace_in_prose(segment: str) -> str:
        def repl(match: re.Match[str]) -> str:
            inner = match.group(1)
            target_part, *alias_parts = inner.split("|", 1)
            target = target_part.strip()
            if target not in lookup and unquote(target) not in lookup:
                return match.group(0)
            alt = alias_parts[0].strip() if alias_parts else Path(target).name
            return f"![{alt}]({target})"

        return WIKILINK_EMBED_RE.sub(repl, segment)

    out: list[str] = []
    pos = 0
    for code_match in FENCE_OR_CODE_RE.finditer(md_text):
        out.append(replace_in_prose(md_text[pos : code_match.start()]))
        out.append(code_match.group(0))
        pos = code_match.end()
    out.append(replace_in_prose(md_text[pos:]))
    return "".join(out)


def _inline_unit_images(
    html_text: str,
    unit: ContentUnit,
    lookup: dict[str, Path],
    data_uri_cache: dict[Path, str],
) -> str:
    if not lookup:
        return html_text

    def to_data_uri(img_path: Path) -> str:
        if img_path not in data_uri_cache:
            mime, _ = mimetypes.guess_type(img_path)
            b64 = base64.b64encode(img_path.read_bytes()).decode("ascii")
            data_uri_cache[img_path] = f"data:{mime or 'image/png'};base64,{b64}"
        return data_uri_cache[img_path]

    def replacer(match: re.Match[str]) -> str:
        prefix, raw_src, suffix = match.group(1), match.group(2), match.group(3)
        unescaped_src = html.unescape(raw_src)
        img_path = lookup.get(unescaped_src) or lookup.get(unquote(unescaped_src))
        if not img_path:
            return match.group(0)
        return f"{prefix}{to_data_uri(img_path)}{suffix}"

    return re.sub(
        r'(<img\b[^>]*?\bsrc=["\'])([^"\']+)(["\'])',
        replacer,
        html_text,
        flags=re.IGNORECASE,
    )


def _render_unit_html(unit: ContentUnit, data_uri_cache: dict[Path, str]) -> str:
    parts: list[str] = []
    if unit.role == "referenced_doc":
        parts.append(f"<h2>附录（引用文档）：{html.escape(unit.title)}</h2>")
    elif unit.role == "data_appendix":
        parts.append(f"<h3>{html.escape(unit.title)}</h3>")

    if unit.summary_note:
        parts.append(f'<div class="summary-note">{html.escape(unit.summary_note)}</div>')

    if unit.format == "markdown":
        lookup = _build_unit_image_lookup(unit)
        md_source = _expand_wikilink_media(unit.content, lookup)
        rendered = markdown.markdown(
            md_source,
            extensions=["fenced_code", "tables", "sane_lists"],
        )
        parts.append(_inline_unit_images(rendered, unit, lookup, data_uri_cache))
    elif unit.content:
        parts.append(f"<pre><code>{html.escape(unit.content)}</code></pre>")

    return "\n".join(parts)


def _render_body_html(bundle: ContextBundle) -> str:
    data_uri_cache: dict[Path, str] = {}
    rendered_units = [_render_unit_html(unit, data_uri_cache) for unit in bundle.units]
    return '\n<hr class="unit-sep" />\n'.join(rendered_units)


def render_pdf(bundle: ContextBundle) -> Path:
    body_html = _render_body_html(bundle)
    full_html = HTML_TEMPLATE.replace("{body}", body_html)
    pdf_path = resolve_artifact_path(bundle, ".pdf")

    chrome_bin = _find_chrome()
    with tempfile.TemporaryDirectory() as tmpdir:
        html_path = Path(tmpdir) / "doc.html"
        html_path.write_text(full_html, encoding="utf-8")

        result = subprocess.run(
            [
                chrome_bin,
                "--headless",
                "--disable-gpu",
                "--no-pdf-header-footer",
                f"--print-to-pdf={pdf_path}",
                html_path.as_uri(),
            ],
            capture_output=True,
            text=True,
        )
        if result.returncode != 0 or not pdf_path.is_file():
            raise RuntimeError(f"PDF 渲染失败：{result.stderr.strip()}")

    return pdf_path


class PdfOutput:
    """[Phase 4b] PDF 输出策略：逐单元局部图片内嵌 + 无头 Chromium 打印后写入剪贴板。"""

    def deliver(self, bundle: ContextBundle) -> DeliveryResult:
        pdf_path = render_pdf(bundle)
        copy_file(pdf_path)

        summary = (
            f"已写入剪贴板 [PDF]：{pdf_path.name}"
            f"（含 {len(bundle.all_local_media)} 张本地图，约 {bundle.total_chars:,} 字符）"
            f"\n临时文件位置：{pdf_path}"
        )
        return DeliveryResult(
            mode_label="PDF",
            summary=summary,
            preview_target=pdf_path,
            artifact_paths=[pdf_path],
        )
