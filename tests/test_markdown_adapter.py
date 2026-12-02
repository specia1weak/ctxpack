from pathlib import Path

from ctxpack.adapters import PlainAdapter, get_adapter
from ctxpack.adapters.markdown_adapter import MarkdownAdapter, load_markdown


def test_load_markdown_basic_without_images(tmp_path: Path) -> None:
    md = tmp_path / "notes.md"
    md.write_text("# Title\n\nJust plain markdown text.\n", encoding="utf-8")

    bundle = load_markdown(md)

    assert bundle.title == "notes"
    assert bundle.primary is not None
    assert bundle.primary.format == "markdown"
    assert bundle.primary.role == "primary"
    assert bundle.primary.source_path == md.resolve()
    assert bundle.primary.resources == []
    assert bundle.warnings == []
    assert bundle.has_local_media is False
    assert bundle.metadata == {"adapter": "markdown"}


def test_load_markdown_collects_local_and_missing_images(tmp_path: Path) -> None:
    assets = tmp_path / "assets"
    assets.mkdir()
    img1 = assets / "chart.png"
    img2 = assets / "with space.jpg"
    img3 = assets / "diagram.webp"
    img4 = assets / "block.png"
    img1.write_bytes(b"png")
    img2.write_bytes(b"jpg")
    img3.write_bytes(b"webp")
    img4.write_bytes(b"png")

    md = tmp_path / "report.md"
    md.write_text(
        "\n".join(
            [
                "![chart](./assets/chart.png)",
                '![dup](assets/chart.png "duplicate resolved path")',
                "![exact dup](./assets/chart.png)",
                "![spaced](<./assets/with space.jpg>)",
                '<img src="assets/diagram.webp" alt="html" />',
                '<div><img src="assets/block.png" alt="block" /></div>',
                "",
                "![missing](./assets/nope.png)",
                "![remote](https://example.com/a.png)",
                "![remote upper](HTTPS://example.com/b.png)",
                "![inline](data:image/png;base64,AAAA)",
                '<img src="http://example.com/c.png">',
            ]
        ),
        encoding="utf-8",
    )

    bundle = MarkdownAdapter().load(md)

    assert bundle.all_local_media == [
        img1.resolve(),
        img2.resolve(),
        img3.resolve(),
        img4.resolve(),
    ]
    assert bundle.has_local_media is True
    assert bundle.primary is not None
    missing_media = [r for r in bundle.primary.resources if r.kind == "media" and not r.exists]
    assert len(missing_media) == 1
    assert missing_media[0].raw_ref == "./assets/nope.png"
    assert missing_media[0].resolved_path == (assets / "nope.png").resolve()

    assert len(bundle.warnings) == 1
    assert "./assets/nope.png" in bundle.warnings[0]
    assert str(missing_media[0].resolved_path) in bundle.warnings[0]


def test_load_markdown_classifies_document_data_and_opaque_links(tmp_path: Path) -> None:
    csv_file = tmp_path / "scores.csv"
    ref_csv = tmp_path / "ref.csv"
    other_md = tmp_path / "other.md"
    archive = tmp_path / "bundle.zip"
    csv_file.write_text("a,b\n1,2\n", encoding="utf-8")
    ref_csv.write_text("x,y\n3,4\n", encoding="utf-8")
    other_md.write_text("# Sec\n", encoding="utf-8")
    archive.write_bytes(b"zip")

    md = tmp_path / "report.md"
    md.write_text(
        "\n".join(
            [
                "[scores](./scores.csv)",
                "[ref][r1]",
                "[other](./other.md#local-heading)",
                "[zip](./bundle.zip)",
                "[missing-doc](./missing.md)",
                "",
                "[r1]: ./ref.csv",
            ]
        ),
        encoding="utf-8",
    )

    bundle = load_markdown(md)
    assert bundle.primary is not None
    assert bundle.has_local_media is False
    # 非嵌入普通文档引用缺失时不在 load 阶段刷屏告警
    assert bundle.warnings == []
    assert [(r.kind, r.raw_ref, r.fragment, r.exists) for r in bundle.primary.resources] == [
        ("data", "./scores.csv", None, True),
        ("data", "./ref.csv", None, True),
        ("document", "./other.md", "local-heading", True),
        ("opaque", "./bundle.zip", None, True),
        ("document", "./missing.md", None, False),
    ]


def test_load_markdown_ignores_images_and_links_inside_code_blocks_and_inline_code(
    tmp_path: Path,
) -> None:
    real_img = tmp_path / "real.png"
    real_img.write_bytes(b"png")

    md = tmp_path / "guide.md"
    md.write_text(
        """# Guide

Inline example `![fake1](missing1.png)`, `[fake-link](missing.csv)`, and `<img src="missing2.png">`.

```markdown
![fake-fenced](missing3.png)
[fake-fenced-link](missing2.csv)
<img src="missing4.png">
```

~~~html
<img src="missing5.png">
~~~

    ![indented-code-block](missing6.png)
    [indented-link](missing3.csv)

Real image: ![real](./real.png)

```
unclosed fence ![fake-unclosed](missing7.png)
""",
        encoding="utf-8",
    )

    bundle = load_markdown(md)
    assert bundle.all_local_media == [real_img.resolve()]
    assert bundle.primary is not None
    assert len(bundle.primary.resources) == 1
    assert bundle.warnings == []


def test_plain_adapter_and_adapter_registry(tmp_path: Path) -> None:
    py_file = tmp_path / "demo.py"
    py_file.write_text("print('ok')\n", encoding="utf-8")
    txt_file = tmp_path / "notes.txt"
    txt_file.write_text("plain text\n", encoding="utf-8")

    py_adapter = get_adapter(py_file)
    assert isinstance(py_adapter, PlainAdapter)
    py_bundle = py_adapter.load(py_file)
    assert py_bundle.primary is not None
    assert py_bundle.primary.format == "code"
    assert py_bundle.primary.code_lang == "python"

    txt_bundle = PlainAdapter().load(txt_file)
    assert txt_bundle.primary is not None
    assert txt_bundle.primary.format == "plain"
    assert txt_bundle.primary.code_lang == ""


def test_repo_readme_loads_without_false_positive_missing_images() -> None:
    readme = Path(__file__).resolve().parent.parent / "README.md"
    bundle = load_markdown(readme)

    assert bundle.title == "README"
    assert bundle.has_local_media is False
    assert bundle.warnings == []


def test_load_markdown_supports_obsidian_wikilinks_and_ignores_code(tmp_path: Path) -> None:
    assets = tmp_path / "assets"
    assets.mkdir()
    img = assets / "diagram.png"
    img.write_bytes(b"png")
    sub_doc = tmp_path / "sub.md"
    sub_doc.write_text("# Sub\n## Sec\n", encoding="utf-8")

    md = tmp_path / "vault.md"
    md.write_text(
        "\n".join(
            [
                "![[assets/diagram.png|400]]",
                "![[sub]]",
                "[[sub#Sec|Jump]]",
                "![[missing.png]]",
                "![[missing_doc.md]]",
                "`![[ignored_inline.png]]`",
                "```",
                "![[ignored_fence.png]]",
                "```",
            ]
        ),
        encoding="utf-8",
    )

    bundle = load_markdown(md)
    assert bundle.all_local_media == [img.resolve()]
    assert bundle.primary is not None
    assert [(r.kind, r.raw_ref, r.fragment, r.is_embed, r.exists) for r in bundle.primary.resources] == [
        ("media", "assets/diagram.png", None, True, True),
        ("document", "sub.md", None, True, True),
        ("document", "sub.md", "Sec", False, True),
        ("media", "missing.png", None, True, False),
        ("document", "missing_doc.md", None, True, False),
    ]
    assert len(bundle.warnings) == 2
    assert "找不到图片 'missing.png'" in bundle.warnings[0]
    assert "找不到嵌入文档 'missing_doc.md'" in bundle.warnings[1]
