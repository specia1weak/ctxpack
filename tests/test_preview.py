import json
from pathlib import Path
import re

import pytest

from ctxpack import cli
from ctxpack.models import ContentUnit, ContextBundle, ResourceRef
from ctxpack.outputs import artifacts, preview, text_output


def test_render_preview_html_aligns_csv_tsv_and_markdown_tables(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(artifacts.tempfile, "gettempdir", lambda: str(tmp_path))

    bundle = ContextBundle(
        units=[
            ContentUnit(
                title="report",
                content=(
                    "# 指标对比\n\n"
                    "| 指标 | 数值 | 说明 |\n"
                    "|---|---:|---|\n"
                    "| DAU | 1200 | 中文列 |\n\n"
                    "```csv\n"
                    "col_a,col_b\n"
                    "# ... 省略 10 行 ...\n"
                    "1,2\n"
                    "```\n\n"
                    "```python\n"
                    "def f():\n\treturn '</script>'\n"
                    "```\n"
                ),
                format="markdown",
            ),
            ContentUnit(
                title="raw.tsv",
                content="k\tv\nalpha\t100\n",
                role="data_appendix",
                format="code",
                code_lang="tsv",
                summary_note="L0 全量",
            ),
        ],
        metadata={"stats": {"estimated_tokens": 99}},
    )

    html_doc = preview.render_preview_html(bundle)

    # Raw 视图中表格被渲染为对齐的 HTML table
    assert html_doc.count('<table class="data-table">') == 3
    assert "<th>指标</th><th>数值</th><th>说明</th>" in html_doc
    assert "<td>DAU</td><td>1200</td><td>中文列</td>" in html_doc
    assert '<tr class="table-note"><td colspan="2"># ... 省略 10 行 ...</td></tr>' in html_doc
    assert "<th>k</th><th>v</th>" in html_doc
    assert "<td>alpha</td><td>100</td>" in html_doc
    assert "\treturn &#x27;&lt;/script&gt;&#x27;" in html_doc

    # Compact / Plain JSON payload 安全转义 </script> 并保留完整原始文本（含表格）
    match = re.search(
        r'<script id="raw-payload" type="application/json">([\s\S]*?)</script>',
        html_doc,
    )
    assert match is not None
    raw_json_str = match.group(1)
    assert "</script>" not in raw_json_str
    decoded = json.loads(raw_json_str.replace("<\\/", "</"))
    assert "alpha\t100" in decoded
    assert "| DAU | 1200 | 中文列 |" in decoded
    assert "buildCompactText" in html_doc
    assert "copyToClipboardWithFallback" in html_doc
    assert 'id="tree-root"' in html_doc

    items_match = re.search(
        r'<script id="preview-items" type="application/json">([\s\S]*?)</script>',
        html_doc,
    )
    assert items_match is not None
    items = json.loads(items_match.group(1).replace("<\\/", "</"))
    assert [it["isTable"] for it in items] == [True, True]
    assert items[0]["fidelity"] == "L0"


def test_render_preview_html_includes_directory_tree_paths_and_media_cards(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(artifacts.tempfile, "gettempdir", lambda: str(tmp_path))
    img = tmp_path / "curve.png"
    img.write_bytes(b"png")

    bundle = ContextBundle(
        units=[
            ContentUnit(
                title="exp",
                content="# 目录打包：exp",
                relative_path=".",
                resources=[ResourceRef("runs/curve.png", "media", img, True, is_embed=True)],
            ),
            ContentUnit(
                title="runs/metrics.csv",
                content="a,b\n1,2",
                role="data_appendix",
                format="code",
                code_lang="csv",
                fidelity="L1",
                relative_path="runs/metrics.csv",
            ),
        ]
    )

    html_doc = preview.render_preview_html(bundle)
    items_match = re.search(
        r'<script id="preview-items" type="application/json">([\s\S]*?)</script>',
        html_doc,
    )
    assert items_match is not None
    items = json.loads(items_match.group(1).replace("<\\/", "</"))
    assert [(it["kind"], it["path"], it["isDegraded"]) for it in items] == [
        ("unit", "00_目录总览.md", False),
        ("unit", "runs/metrics.csv", True),
        ("media", "runs/curve.png", False),
    ]
    assert img.as_uri() in html_doc


def test_open_preview_canvas_uses_chrome_app_mode_and_falls_back_to_open(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(artifacts.tempfile, "gettempdir", lambda: str(tmp_path))
    monkeypatch.setattr(preview, "find_chrome", lambda: "/mock/Chrome")

    popen_calls: list[list[str]] = []
    monkeypatch.setattr(
        preview.subprocess,
        "Popen",
        lambda cmd, **kwargs: popen_calls.append(cmd),
    )

    bundle = ContextBundle(units=[ContentUnit(title="demo", content="hello\n\tworld")])
    out = preview.open_preview_canvas(bundle)

    assert out.is_file()
    assert out.name == "demo.preview.html"
    assert popen_calls == [
        ["/mock/Chrome", f"--app={out.as_uri()}", "--start-maximized"]
    ]

    # 无 Chromium 时退回系统 open
    monkeypatch.setattr(
        preview,
        "find_chrome",
        lambda: (_ for _ in ()).throw(RuntimeError("no browser")),
    )
    run_calls: list[list[str]] = []
    monkeypatch.setattr(
        preview.subprocess,
        "run",
        lambda cmd, check=False: run_calls.append(cmd),
    )

    out2 = preview.open_preview_canvas(bundle)
    assert run_calls == [["open", str(out2)]]


def test_cli_preview_flag_opens_canvas(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    md = tmp_path / "note.md"
    md.write_text("# Note\n\nline1\n\tindented\n", encoding="utf-8")

    monkeypatch.setattr(text_output, "copy_text", lambda _t: None)
    previewed: list[Path] = []
    fake_html = tmp_path / "note.preview.html"
    monkeypatch.setattr(
        cli,
        "open_preview_canvas",
        lambda _b: previewed.append(fake_html) or fake_html,
    )

    cli.main([str(md), "-p"])
    out = capsys.readouterr().out
    assert previewed == [fake_html]
    assert f"预览画布：{fake_html}" in out
