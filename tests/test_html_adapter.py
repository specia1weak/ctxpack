import base64
from pathlib import Path

import pytest

from ctxpack.adapters import HtmlAdapter, PlainAdapter, get_adapter
from ctxpack.adapters import html_adapter
from ctxpack.adapters.html_adapter import parse_html_to_bundle
from ctxpack.outputs import FilesOutput, artifacts, files_output, pdf_output
from ctxpack.protocols import RunConfig


def _b64_bytes(size: int, tag: bytes = b"\x89PNG\r\n\x1a\n") -> str:
    payload = tag + (b"A" * max(0, size - len(tag)))
    return base64.b64encode(payload).decode("ascii")


def test_parse_html_singlefile_filters_junk_materializes_data_images_and_keeps_code_lang(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(html_adapter.tempfile, "gettempdir", lambda: str(tmp_path))

    good_b64 = _b64_bytes(512)
    tiny_b64 = _b64_bytes(64)
    small_svg_b64 = base64.b64encode(b"<svg></svg>").decode("ascii")

    article_paras = "".join(
        f"<p>Paragraph {i}: detailed technical explanation about local context packing and AST processing.</p>"
        for i in range(8)
    )
    html_text = f"""<!--
 Page saved with SingleFile
 url: https://example.com/posts/deep-dive
 saved date: Fri Nov 27 2026
-->
<!doctype html>
<html>
<head><title>Deep Dive Article</title></head>
<body>
  <nav><a href="/home">Home</a><a href="/about">About</a></nav>
  <article>
    <h1>Deep Dive Article</h1>
    {article_paras}
    <img src="data:image/png;base64,{good_b64}" alt="arch" />
    <img src="data:image/png;base64,{good_b64}" alt="arch-dup" />
    <img src="data:image/png;base64,{tiny_b64}" alt="tracking-pixel" />
    <img src="data:image/png;base64,{good_b64}" width="16" height="16" alt="small-icon" />
    <img src="data:image/svg+xml;base64,{small_svg_b64}" alt="ui-svg" />
    <pre><code class="language-python">def hello():
    return "world"</code></pre>
  </article>
  <footer>Copyright 2026</footer>
</body>
</html>
"""

    bundle = parse_html_to_bundle(html_text, source_path=tmp_path / "article.html")
    assert bundle.content_mutated is True
    assert bundle.title == "Deep Dive Article"
    assert bundle.metadata["origin_url"] == "https://example.com/posts/deep-dive"
    assert bundle.primary is not None
    assert "来源: https://example.com/posts/deep-dive" in bundle.primary.summary_note

    # 仅保留 1 张有效大图（去重），过滤追踪图、16x16 小图标与 <4KB SVG
    assert len(bundle.all_local_media) == 1
    saved_img = bundle.all_local_media[0]
    assert saved_img.is_file()
    assert saved_img.suffix == ".png"
    assert saved_img.parent.parent.name == "html_assets"

    md = bundle.primary.content
    assert f"![arch](./assets/{saved_img.name})" in md
    assert "Home" not in md
    assert "Copyright 2026" not in md
    assert "```python\ndef hello():" in md

    # 下游 PdfOutput 可直接内嵌解出来的图片
    body_html = pdf_output._render_body_html(bundle)
    assert f"data:image/png;base64,{good_b64}" in body_html


def test_parse_html_normalizes_lazy_images_and_noscript_before_readability(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(html_adapter.tempfile, "gettempdir", lambda: str(tmp_path))

    lazy_b64 = _b64_bytes(400, b"\xff\xd8\xff")
    pic_b64 = _b64_bytes(420)
    noscript_b64 = _b64_bytes(380)

    long_text = "".join(f"<p>Section {i} body content for readability threshold check.</p>" for i in range(8))
    html_text = f"""<!doctype html>
<html><head><title>Lazy Page</title></head>
<body>
  <article>
    {long_text}
    <img src="data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7" data-src="data:image/jpeg;base64,{lazy_b64}" alt="lazy" />
    <picture>
      <source srcset="data:image/png;base64,{pic_b64} 2x" />
      <img alt="pic" />
    </picture>
    <noscript><img src="data:image/png;base64,{noscript_b64}" alt="ns" /></noscript>
  </article>
</body></html>
"""

    bundle = parse_html_to_bundle(html_text)
    assert len(bundle.all_local_media) == 3


def test_parse_html_selector_raw_html_and_short_readability_fallback(tmp_path: Path) -> None:
    html_text = """<!doctype html>
<html><head><title>Board</title></head>
<body>
  <nav>Sidebar Nav</nav>
  <main>
    <div id="issue-1">Issue body line</div>
    <table><tr><th>Col</th></tr><tr><td>Val</td></tr></table>
  </main>
  <footer>Site Footer</footer>
</body></html>
"""

    # 默认模式遇到极短非文章页触发回退，不丢主体表格，且记录告警
    fallback_bundle = parse_html_to_bundle(html_text)
    assert fallback_bundle.primary is not None
    assert "Issue body line" in fallback_bundle.primary.content
    assert "Val" in fallback_bundle.primary.content
    assert "Sidebar Nav" not in fallback_bundle.primary.content
    assert any("自动回退" in w for w in fallback_bundle.warnings)

    # --selector 精准抽取
    selected = parse_html_to_bundle(html_text, selector="#issue-1")
    assert selected.primary is not None
    assert "Issue body line" in selected.primary.content
    assert "Val" not in selected.primary.content
    assert selected.warnings == []

    # --raw-html 保留主体标签清洗
    raw_mode = parse_html_to_bundle(html_text, raw_html=True)
    assert raw_mode.primary is not None
    assert "Val" in raw_mode.primary.content
    assert raw_mode.warnings == []


def test_html_adapter_relative_images_and_files_output_materialization(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(artifacts.tempfile, "gettempdir", lambda: str(tmp_path / "tmp"))
    monkeypatch.setattr(html_adapter.tempfile, "gettempdir", lambda: str(tmp_path / "tmp"))
    monkeypatch.setattr(files_output, "copy_files", lambda _paths: None)

    files_dir = tmp_path / "page_files"
    files_dir.mkdir()
    local_img = files_dir / "diagram.png"
    local_img.write_bytes(b"PNGDATA" * 60)

    html_file = tmp_path / "saved.html"
    html_file.write_text(
        "<html><head><title>Saved</title></head><body><main>"
        "<p>Local image test</p>"
        '<img src="page_files/diagram.png" alt="diag" />'
        '<img src="page_files/missing.png" alt="miss" />'
        "</main></body></html>",
        encoding="utf-8",
    )

    bundle = HtmlAdapter(raw_html=True).load(html_file)
    assert bundle.all_local_media == [local_img.resolve()]
    assert any("missing.png" in w for w in bundle.warnings)

    # content_mutated=True 确保 --files 不会把原始 .html 塞进剪贴板，而是落盘转换后的 .md
    delivery = FilesOutput().deliver(bundle)
    assert delivery.preview_target is not None
    assert delivery.preview_target.suffix == ".md"
    assert html_file.resolve() not in delivery.artifact_paths
    assert delivery.artifact_paths == [delivery.preview_target, local_img.resolve()]


def test_get_adapter_distinguishes_html_from_as_plain(tmp_path: Path) -> None:
    html_file = tmp_path / "index.html"
    html_file.write_text("<h1>Hi</h1>\n", encoding="utf-8")

    default_adapter = get_adapter(html_file, RunConfig())
    assert isinstance(default_adapter, HtmlAdapter)

    plain_adapter = get_adapter(html_file, RunConfig(as_plain=True))
    assert isinstance(plain_adapter, PlainAdapter)
    plain_bundle = plain_adapter.load(html_file)
    assert plain_bundle.primary is not None
    assert plain_bundle.primary.format == "code"
    assert plain_bundle.primary.code_lang == "html"
    assert plain_bundle.primary.content == "<h1>Hi</h1>\n"
