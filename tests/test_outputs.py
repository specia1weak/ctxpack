import ast
import base64
from pathlib import Path
import subprocess

import pytest

from ctxpack.models import ContentUnit, ContextBundle, ResourceRef
from ctxpack.outputs import (
    FilesOutput,
    PdfOutput,
    TextOutput,
    artifacts,
    clipboard,
    files_output,
    get_output_strategy,
    pdf_output,
    preview,
    text_output,
)
from ctxpack.outputs.serializer import serialize


def test_outputs_never_import_adapters_middlewares_or_projectors() -> None:
    forbidden = ("adapters", "middlewares", "projectors")
    for mod in (pdf_output, text_output, files_output, artifacts, clipboard, preview):
        source = Path(mod.__file__).read_text(encoding="utf-8")
        tree = ast.parse(source)
        imported: list[str] = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.extend(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.append(node.module)
        assert not any(any(bad in name for bad in forbidden) for name in imported)


def test_serializer_fast_path_multi_unit_and_dynamic_fences() -> None:
    single = ContextBundle(units=[ContentUnit(title="doc", content="raw body\n")])
    assert serialize(single) == "raw body\n"

    multi = ContextBundle(
        units=[
            ContentUnit(title="main", content="# Main\n"),
            ContentUnit(
                title="sub",
                content="## Sub\ncontent",
                role="referenced_doc",
                summary_note="L1 大纲模式：已裁剪正文",
            ),
            ContentUnit(
                title="snippet.md",
                content="here is ```python\ncode\n``` inside",
                role="data_appendix",
                format="code",
                code_lang="markdown",
                summary_note="L0 全量",
            ),
        ]
    )

    text = serialize(multi)
    assert "## 附录（引用文档）：sub" in text
    assert "> L1 大纲模式：已裁剪正文" in text
    assert "### snippet.md" in text
    # 正文里含 3 个反引号，外层必须自动升为 4 个反引号防止击穿
    assert "````markdown\nhere is ```python\ncode\n``` inside\n````" in text


def test_pdf_isolates_same_named_images_per_unit_and_caches_reads(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dir_a = tmp_path / "a"
    dir_b = tmp_path / "b"
    dir_a.mkdir()
    dir_b.mkdir()
    img_a = dir_a / "chart.png"
    img_b = dir_b / "chart.png"
    img_a.write_bytes(b"PNG_A")
    img_b.write_bytes(b"PNG_B")

    read_counts: dict[Path, int] = {img_a: 0, img_b: 0}
    orig_read_bytes = Path.read_bytes

    def counting_read_bytes(self: Path) -> bytes:
        if self in read_counts:
            read_counts[self] += 1
        return orig_read_bytes(self)

    monkeypatch.setattr(Path, "read_bytes", counting_read_bytes)

    bundle = ContextBundle(
        units=[
            ContentUnit(
                title="main",
                content="![a1](./chart.png)\n\n![a2](./chart.png)\n",
                role="primary",
                resources=[ResourceRef("./chart.png", "media", img_a, True, is_embed=True)],
            ),
            ContentUnit(
                title="sub",
                content="![b1](./chart.png)\n",
                role="referenced_doc",
                resources=[ResourceRef("./chart.png", "media", img_b, True, is_embed=True)],
            ),
        ]
    )

    body_html = pdf_output._render_body_html(bundle)
    b64_a = base64.b64encode(b"PNG_A").decode("ascii")
    b64_b = base64.b64encode(b"PNG_B").decode("ascii")

    assert body_html.count(f"data:image/png;base64,{b64_a}") == 2
    assert body_html.count(f"data:image/png;base64,{b64_b}") == 1
    assert read_counts == {img_a: 1, img_b: 1}


def test_pdf_expands_wikilink_media_outside_code_segments(tmp_path: Path) -> None:
    img = tmp_path / "chart.png"
    img.write_bytes(b"WIKI_PNG")

    bundle = ContextBundle(
        units=[
            ContentUnit(
                title="wiki",
                content="Real: ![[chart.png|300]]\n\nCode: `![[chart.png]]`\n",
                resources=[ResourceRef("chart.png", "media", img, True, is_embed=True)],
            )
        ]
    )

    body_html = pdf_output._render_body_html(bundle)
    b64 = base64.b64encode(b"WIKI_PNG").decode("ascii")
    assert body_html.count(f"data:image/png;base64,{b64}") == 1
    assert "<code>![[chart.png]]</code>" in body_html


def test_pdf_renders_code_and_plain_units_with_html_escaping() -> None:
    bundle = ContextBundle(
        units=[
            ContentUnit(
                title="raw",
                content="<script>alert('x')</script> & diff",
                format="plain",
            ),
            ContentUnit(
                title="data.csv",
                content="a,b\n1,2",
                role="data_appendix",
                format="code",
                code_lang="csv",
                summary_note="L0 全量：1 行",
            ),
        ]
    )

    body = pdf_output._render_body_html(bundle)
    assert "&lt;script&gt;alert(&#x27;x&#x27;)&lt;/script&gt; &amp; diff" in body
    assert "<h3>data.csv</h3>" in body
    assert "L0 全量：1 行" in body


def test_resolve_artifact_path_isolates_same_filename_and_sanitizes_title(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(artifacts.tempfile, "gettempdir", lambda: str(tmp_path))

    b1 = ContextBundle(units=[ContentUnit(title="report", content="a", source_path=Path("/p1/report.md"))])
    b2 = ContextBundle(units=[ContentUnit(title="report", content="a", source_path=Path("/p2/report.md"))])
    b3 = ContextBundle(units=[ContentUnit(title='a/b:c*d?"<>|', content="diff")])
    b4 = ContextBundle(units=[ContentUnit(title="   ", content="diff 2")])

    out1 = artifacts.resolve_artifact_path(b1, ".pdf")
    out2 = artifacts.resolve_artifact_path(b2, ".pdf")
    out3 = artifacts.resolve_artifact_path(b3, ".md")
    out4 = artifacts.resolve_artifact_path(b4, ".pdf")

    assert out1.name == "report.pdf"
    assert out2.name == "report.pdf"
    assert out1.parent != out2.parent
    assert len(out1.parent.name) == 8
    assert out3.name == "a_b_c_d_.md"
    assert out4.name == "context.pdf"


def test_clipboard_copy_files_invokes_jxa_and_validates_non_empty(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with pytest.raises(ValueError, match="至少需要传入一个文件路径"):
        clipboard.copy_files([])

    calls: list[list[str]] = []
    monkeypatch.setattr(
        clipboard.subprocess,
        "run",
        lambda cmd, check=False: calls.append(cmd),
    )

    f1 = tmp_path / "a.md"
    f2 = tmp_path / "b.png"
    clipboard.copy_files([f1, f2])
    assert len(calls) == 1
    assert calls[0][:4] == ["osascript", "-l", "JavaScript", "-e"]
    assert calls[0][5:] == [str(f1.resolve()), str(f2.resolve())]


def test_files_output_uses_source_directly_when_unmutated_single_unit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    md = tmp_path / "report.md"
    img = tmp_path / "chart.png"
    md.write_text("![chart](./chart.png)\n", encoding="utf-8")
    img.write_bytes(b"png")

    copied: list[list[Path]] = []
    monkeypatch.setattr(files_output, "copy_files", lambda paths: copied.append(list(paths)))

    bundle = ContextBundle(
        units=[
            ContentUnit(
                title="report",
                content="![chart](./chart.png)\n",
                source_path=md,
                resources=[ResourceRef("./chart.png", "media", img, True, is_embed=True)],
            )
        ]
    )

    delivery = FilesOutput().deliver(bundle)
    assert delivery.mode_label == "多文件"
    assert delivery.preview_target == md.resolve()
    assert delivery.artifact_paths == [md.resolve(), img.resolve()]
    assert copied == [[md.resolve(), img.resolve()]]
    assert "临时文件位置" not in delivery.summary


def test_files_output_materializes_temp_md_when_mutated_or_multi_unit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(artifacts.tempfile, "gettempdir", lambda: str(tmp_path))

    orig_md = tmp_path / "secret.md"
    orig_md.write_text("SECRET_KEY=raw\n", encoding="utf-8")
    img = tmp_path / "chart.png"
    img.write_bytes(b"png")

    copied: list[list[Path]] = []
    monkeypatch.setattr(files_output, "copy_files", lambda paths: copied.append(list(paths)))

    mutated = ContextBundle(
        units=[
            ContentUnit(
                title="secret",
                content="SECRET_KEY=***\n",
                source_path=orig_md,
                resources=[ResourceRef("./chart.png", "media", img, True, is_embed=True)],
            )
        ],
        content_mutated=True,
    )

    delivery = FilesOutput().deliver(mutated)
    assert delivery.preview_target is not None
    assert delivery.preview_target != orig_md.resolve()
    assert delivery.preview_target.is_file()
    assert delivery.preview_target.read_text(encoding="utf-8") == "SECRET_KEY=***\n"
    assert orig_md.resolve() not in delivery.artifact_paths
    assert delivery.artifact_paths == [delivery.preview_target, img.resolve()]
    assert copied == [delivery.artifact_paths]
    assert "临时文件位置" in delivery.summary


def test_output_strategy_routing_and_render_pdf_execution(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plain = ContextBundle(units=[ContentUnit(title="plain", content="hi")])
    with_img = ContextBundle(
        units=[
            ContentUnit(
                title="img",
                content="hi",
                resources=[ResourceRef("./a.png", "media", tmp_path / "a.png", True)],
            )
        ]
    )

    assert isinstance(get_output_strategy("auto", plain), TextOutput)
    assert isinstance(get_output_strategy("auto", with_img), PdfOutput)
    assert isinstance(get_output_strategy("text", with_img), TextOutput)
    assert isinstance(get_output_strategy("pdf", plain), PdfOutput)
    assert isinstance(get_output_strategy("files", plain), FilesOutput)

    monkeypatch.setattr(artifacts.tempfile, "gettempdir", lambda: str(tmp_path))
    monkeypatch.setattr(pdf_output, "_find_chrome", lambda: "/mock/chrome")

    def fake_run_ok(cmd: list[str], capture_output: bool, text: bool):
        for arg in cmd:
            if arg.startswith("--print-to-pdf="):
                Path(arg.split("=", 1)[1]).write_bytes(b"%PDF-1.4")
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(pdf_output.subprocess, "run", fake_run_ok)
    copied: list[Path] = []
    monkeypatch.setattr(pdf_output, "copy_file", copied.append)

    delivery = PdfOutput().deliver(with_img)
    assert delivery.mode_label == "PDF"
    assert delivery.preview_target is not None and delivery.preview_target.is_file()
    assert copied == [delivery.preview_target]

    def fake_run_fail(cmd: list[str], capture_output: bool, text: bool):
        return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="boom")

    monkeypatch.setattr(pdf_output.subprocess, "run", fake_run_fail)
    delivery.preview_target.unlink()
    with pytest.raises(RuntimeError, match="PDF 渲染失败：boom"):
        pdf_output.render_pdf(with_img)
