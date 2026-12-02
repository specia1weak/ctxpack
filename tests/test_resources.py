from pathlib import Path

from ctxpack.resources import classify_resource, resolve_resource


def test_classify_resource_four_categories() -> None:
    assert classify_resource(Path("chart.PNG")) == "media"
    assert classify_resource(Path("doc.md")) == "document"
    assert classify_resource(Path("table.csv")) == "data"
    assert classify_resource(Path("payload.json")) == "data"
    assert classify_resource(Path("script.py")) == "data"
    assert classify_resource(Path("archive.zip")) == "opaque"
    assert classify_resource(Path("sheet.xlsx")) == "data"
    assert classify_resource(Path("table.parquet")) == "data"
    assert classify_resource(Path("legacy.xls")) == "opaque"
    assert classify_resource(Path("report.pdf")) == "opaque"
    assert classify_resource(Path("report.pdf"), is_embed=True) == "opaque"
    assert classify_resource(Path("bitmap.bmp"), is_embed=True) == "media"
    assert classify_resource(Path("diagram"), is_embed=True) == "media"


def test_resolve_resource_skips_remote_anchors_and_directories(tmp_path: Path) -> None:
    sub_dir = tmp_path / "docs"
    sub_dir.mkdir()

    for target in (
        "",
        "   ",
        "#section",
        "//cdn.example.com/a.png",
        "https://example.com/a.png",
        "HTTPS://example.com/a.png",
        "http://example.com/a.png",
        "data:image/png;base64,AAAA",
        "mailto:user@example.com",
        "javascript:void(0)",
        "./docs/",
    ):
        assert resolve_resource(target, tmp_path) is None


def test_resolve_resource_splits_fragment_and_handles_literal_hash(tmp_path: Path) -> None:
    other = tmp_path / "59.md"
    other.write_text("# 异常归因\n", encoding="utf-8")

    ref = resolve_resource("./59.md#异常归因", tmp_path)
    assert ref is not None
    assert ref.raw_ref == "./59.md"
    assert ref.fragment == "异常归因"
    assert ref.kind == "document"
    assert ref.resolved_path == other.resolve()
    assert ref.exists is True

    literal_hash = tmp_path / "issue#1.png"
    literal_hash.write_bytes(b"png")
    ref_hash = resolve_resource("./issue#1.png", tmp_path, is_embed=True)
    assert ref_hash is not None
    assert ref_hash.raw_ref == "./issue#1.png"
    assert ref_hash.fragment is None
    assert ref_hash.kind == "media"
    assert ref_hash.resolved_path == literal_hash.resolve()
    assert ref_hash.exists is True


def test_resolve_resource_decodes_file_uri_url_encoding_and_entities(tmp_path: Path) -> None:
    img = tmp_path / "a&b c.png"
    img.write_bytes(b"png")

    ref1 = resolve_resource("file://./a%26b%20c.png", tmp_path, is_embed=True)
    ref2 = resolve_resource("a&amp;b%20c.png", tmp_path, is_embed=True)

    assert ref1 is not None and ref1.exists is True and ref1.resolved_path == img.resolve()
    assert ref2 is not None and ref2.exists is True and ref2.resolved_path == img.resolve()
