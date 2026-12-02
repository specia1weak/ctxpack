from pathlib import Path

import pytest

from ctxpack import cli
from ctxpack.outputs import artifacts, files_output, pdf_output, text_output


def test_cli_missing_target_exits_1(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    missing = tmp_path / "nope.md"
    with pytest.raises(SystemExit) as exc:
        cli.main([str(missing)])
    assert exc.value.code == 1
    assert "找不到文件" in capsys.readouterr().err


def test_cli_unsupported_extension_exits_1(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    bin_file = tmp_path / "archive.zip"
    bin_file.write_bytes(b"zip")
    with pytest.raises(SystemExit) as exc:
        cli.main([str(bin_file)])
    assert exc.value.code == 1
    assert "暂不支持 .zip 格式" in capsys.readouterr().err


def test_cli_mode_flags_are_mutually_exclusive(tmp_path: Path) -> None:
    md = tmp_path / "doc.md"
    md.write_text("hi", encoding="utf-8")
    for pair in (("--pdf", "--text"), ("--pdf", "--files"), ("--text", "--files")):
        with pytest.raises(SystemExit) as exc:
            cli.main([str(md), *pair])
        assert exc.value.code == 2


def test_cli_plain_markdown_copies_text(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    md = tmp_path / "plain.md"
    md.write_text("# Hello\nWorld\n", encoding="utf-8")

    copied_texts: list[str] = []
    copied_files: list[Path] = []
    monkeypatch.setattr(text_output, "copy_text", copied_texts.append)
    monkeypatch.setattr(pdf_output, "copy_file", copied_files.append)
    monkeypatch.setattr(
        pdf_output,
        "render_pdf",
        lambda _b: pytest.fail("render_pdf should not be called in text mode"),
    )

    cli.main([str(md)])
    out = capsys.readouterr().out
    assert copied_texts == ["# Hello\nWorld\n"]
    assert copied_files == []
    assert "[纯文本]：plain.md" in out


def test_cli_markdown_with_images_renders_pdf_and_prints_warnings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    img = tmp_path / "a.png"
    img.write_bytes(b"png")
    md = tmp_path / "with_img.md"
    md.write_text("![ok](./a.png)\n![miss](./missing.png)\n", encoding="utf-8")

    fake_pdf = tmp_path / "out" / "with_img.pdf"
    copied_files: list[Path] = []
    copied_texts: list[str] = []

    monkeypatch.setattr(pdf_output, "render_pdf", lambda _b: fake_pdf)
    monkeypatch.setattr(pdf_output, "copy_file", copied_files.append)
    monkeypatch.setattr(text_output, "copy_text", copied_texts.append)

    cli.main([str(md)])
    captured = capsys.readouterr()

    assert "警告：找不到图片 './missing.png'" in captured.err
    assert copied_files == [fake_pdf]
    assert copied_texts == []
    assert "[PDF]：with_img.pdf（含 1 张本地图" in captured.out
    assert str(fake_pdf) in captured.out


def test_cli_text_flag_overrides_images_and_pdf_flag_forces_pdf(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    img = tmp_path / "a.png"
    img.write_bytes(b"png")
    md_with_img = tmp_path / "img.md"
    md_with_img.write_text("![ok](./a.png)\n", encoding="utf-8")

    md_plain = tmp_path / "plain.md"
    md_plain.write_text("text only\n", encoding="utf-8")

    copied_texts: list[str] = []
    copied_files: list[Path] = []
    fake_pdf = tmp_path / "plain.pdf"
    monkeypatch.setattr(text_output, "copy_text", copied_texts.append)
    monkeypatch.setattr(pdf_output, "copy_file", copied_files.append)
    monkeypatch.setattr(pdf_output, "render_pdf", lambda _b: fake_pdf)

    cli.main([str(md_with_img), "--text"])
    assert copied_texts == ["![ok](./a.png)\n"]
    assert copied_files == []

    cli.main([str(md_plain), "--pdf"])
    assert copied_files == [fake_pdf]


def test_cli_open_and_reveal_flags(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    md = tmp_path / "doc.md"
    md.write_text("hi", encoding="utf-8")

    monkeypatch.setattr(text_output, "copy_text", lambda _t: None)
    sub_calls: list[list[str]] = []
    monkeypatch.setattr(
        cli.subprocess,
        "run",
        lambda cmd, check=False: sub_calls.append(cmd),
    )

    cli.main([str(md), "-o", "-r"])
    resolved = str(md.resolve())
    assert sub_calls == [["open", resolved], ["open", "-R", resolved]]


def test_cli_inlines_linked_csv_via_pipeline_middleware(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    csv_file = tmp_path / "data.csv"
    csv_file.write_text("k,v\nalpha,1\nbeta,2\n", encoding="utf-8")

    md = tmp_path / "analysis.md"
    md.write_text("# Analysis\n\nSee [data](./data.csv).\n", encoding="utf-8")

    copied_texts: list[str] = []
    monkeypatch.setattr(text_output, "copy_text", copied_texts.append)

    cli.main([str(md)])
    out = capsys.readouterr().out

    assert len(copied_texts) == 1
    assert "### data.csv（引用：./data.csv）" in copied_texts[0]
    assert "```csv\nk,v\nalpha,1\nbeta,2\n```" in copied_texts[0]
    assert "[纯文本]：analysis.md" in out


def test_cli_files_mode_with_csv_and_media_materializes_md_and_copies_all(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(artifacts.tempfile, "gettempdir", lambda: str(tmp_path / "tmp"))

    img = tmp_path / "chart.png"
    img.write_bytes(b"png")
    csv_file = tmp_path / "metrics.csv"
    csv_file.write_text("x,y\n1,2\n", encoding="utf-8")

    md = tmp_path / "report.md"
    md.write_text("# Report\n\n![chart](./chart.png)\n\n[metrics](./metrics.csv)\n", encoding="utf-8")

    copied_batches: list[list[Path]] = []
    monkeypatch.setattr(files_output, "copy_files", lambda paths: copied_batches.append(list(paths)))

    cli.main([str(md), "--files"])
    out = capsys.readouterr().out

    assert len(copied_batches) == 1
    batch = copied_batches[0]
    assert len(batch) == 2
    assert batch[0] != md.resolve()
    assert batch[0].name == "report.md"
    assert "metrics.csv" in batch[0].read_text(encoding="utf-8")
    assert batch[1] == img.resolve()
    assert "[多文件]：report.md + 1 张本地图（共 2 个文件" in out


def test_cli_depth_detail_no_embed_and_redact_flags(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(artifacts.tempfile, "gettempdir", lambda: str(tmp_path / "tmp"))

    csv_file = tmp_path / "metrics.csv"
    csv_file.write_text("id,val\n1,10\n2,20\n", encoding="utf-8")
    sub_md = tmp_path / "sub.md"
    sub_md.write_text("# Sub\ntoken=sk-secretkey1234567890abcdef\n", encoding="utf-8")
    main_md = tmp_path / "main.md"
    main_md.write_text("# Main\n[sub](./sub.md)\n[m](./metrics.csv)\n", encoding="utf-8")

    copied_texts: list[str] = []
    monkeypatch.setattr(text_output, "copy_text", copied_texts.append)

    cli.main([str(main_md), "-d", "1", "--detail", "schema", "--redact"])
    out = capsys.readouterr().out

    assert len(copied_texts) == 1
    body = copied_texts[0]
    assert "## 附录（引用文档）：sub" in body
    assert "sk-secretkey1234567890abcdef" not in body
    assert "[REDACTED_API_KEY]" in body
    assert "| id | int |" in body
    assert "上下文统计：" in out
    assert "已脱敏" in out

    copied_texts.clear()
    cli.main([str(main_md), "--no-embed-data"])
    assert "### metrics.csv" not in copied_texts[0]


def test_cli_html_and_as_plain_selector_raw_html_flags(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    html_file = tmp_path / "page.html"
    html_file.write_text(
        "<html><head><title>Page</title></head><body>"
        "<nav>Menu</nav>"
        "<div id='target'><p>Target Content</p></div>"
        "<div id='other'><p>Other Content</p></div>"
        "</body></html>",
        encoding="utf-8",
    )

    copied_texts: list[str] = []
    monkeypatch.setattr(text_output, "copy_text", copied_texts.append)

    cli.main([str(html_file), "--selector", "#target"])
    assert "Target Content" in copied_texts[-1]
    assert "Other Content" not in copied_texts[-1]

    cli.main([str(html_file), "--raw-html"])
    assert "Target Content" in copied_texts[-1]
    assert "Other Content" in copied_texts[-1]
    assert "Menu" not in copied_texts[-1]

    cli.main([str(html_file), "--as-plain"])
    assert "<nav>Menu</nav>" in copied_texts[-1]
