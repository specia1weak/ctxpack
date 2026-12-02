import base64
import mimetypes
import re
import subprocess
import tempfile
from pathlib import Path

import markdown

from ctxpack.adapters.markdown import resolve_local_image
from ctxpack.pipeline import ContextPayload

CHROME_CANDIDATES = [
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
    "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
    "/Applications/Arc.app/Contents/MacOS/Arc",
]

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
  }
  code { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; }
  table { border-collapse: collapse; width: 100%; margin: 10px 0; font-size: 12px; }
  th, td { border: 1px solid #ccc; padding: 6px 8px; text-align: left; }
  img { max-width: 100%; height: auto; display: block; margin: 8px 0; }
</style>
</head>
<body>
{body}
</body>
</html>
"""


def _find_chrome() -> str:
    for candidate in CHROME_CANDIDATES:
        if Path(candidate).is_file():
            return candidate
    raise RuntimeError("未找到可用的 Chromium 系浏览器（Chrome / Edge / Brave / Arc）。")


def _inline_local_images(html: str, md_path: Path | None) -> str:
    if md_path is None:
        return html

    def replacer(match: re.Match[str]) -> str:
        prefix, src, suffix = match.group(1), match.group(2), match.group(3)
        _, img_path = resolve_local_image(src, md_path)
        if not img_path:
            return match.group(0)
        mime, _ = mimetypes.guess_type(img_path)
        b64 = base64.b64encode(img_path.read_bytes()).decode("ascii")
        return f"{prefix}data:{mime or 'image/png'};base64,{b64}{suffix}"

    return re.sub(
        r'(<img\b[^>]*?\bsrc=["\'])([^"\']+)(["\'])',
        replacer,
        html,
        flags=re.IGNORECASE,
    )


def render_pdf(payload: ContextPayload) -> Path:
    body_html = markdown.markdown(
        payload.content,
        extensions=["fenced_code", "tables", "sane_lists"],
    )
    body_html = _inline_local_images(body_html, payload.source_path)
    full_html = HTML_TEMPLATE.replace("{body}", body_html)

    out_dir = Path(tempfile.gettempdir()) / "ctxpack"
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = payload.source_path.stem if payload.source_path else "context"
    pdf_path = out_dir / f"{stem}.pdf"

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