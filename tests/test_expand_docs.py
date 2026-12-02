from pathlib import Path

from ctxpack.adapters import MarkdownAdapter
from ctxpack.middlewares.expand_docs import make_expand_docs_middleware, slice_markdown_section
from ctxpack.models import ContextBudget
from ctxpack.outputs import pdf_output
from ctxpack.protocols import RunConfig


def test_slice_markdown_section_ignores_code_fences_and_stops_at_peer_heading() -> None:
    doc = """# Top
intro
## 目标章节
first line
```python
## 伪标题（在代码块里不应截断）
```
### 子节
detail
## 下一同级章节
other
"""
    sliced, found = slice_markdown_section(doc, "目标章节")
    assert found is True
    assert "first line" in sliced
    assert "## 伪标题（在代码块里不应截断）" in sliced
    assert "### 子节" in sliced
    assert "## 下一同级章节" not in sliced

    _, missing = slice_markdown_section(doc, "不存在的标题")
    assert missing is False


def test_expand_docs_default_depth_zero_expands_only_embeds(tmp_path: Path) -> None:
    embed_md = tmp_path / "embed.md"
    nav_md = tmp_path / "nav.md"
    embed_md.write_text("# Embedded\nfrom embed\n", encoding="utf-8")
    nav_md.write_text("# Nav\nfrom nav\n", encoding="utf-8")

    main_md = tmp_path / "main.md"
    main_md.write_text("![[embed]]\n[nav](./nav.md)\n", encoding="utf-8")

    bundle = MarkdownAdapter().load(main_md)
    res = make_expand_docs_middleware(RunConfig(max_doc_depth=0))(bundle)

    assert len(res.units) == 2
    assert res.units[1].role == "referenced_doc"
    assert res.units[1].title == "embed"
    assert "from embed" in res.units[1].content


def test_expand_docs_bfs_depth_cycle_prevention_and_anchor_slicing(tmp_path: Path) -> None:
    leaf = tmp_path / "leaf.md"
    leaf.write_text("# Leaf\n## 归因\nroot cause\n## 其他\nignore\n", encoding="utf-8")

    mid = tmp_path / "mid.md"
    mid.write_text("# Mid\n[leaf](./leaf.md#归因)\n[back](./main.md)\n", encoding="utf-8")

    main = tmp_path / "main.md"
    main.write_text("# Main\n[mid](./mid.md)\n[dup](./mid.md)\n[miss](#none)\n", encoding="utf-8")

    # depth=1 只展开 mid，不展开 leaf
    b1 = make_expand_docs_middleware(RunConfig(max_doc_depth=1))(MarkdownAdapter().load(main))
    assert [u.title for u in b1.units] == ["main", "mid"]

    # depth=2 展开 mid 与 leaf#归因，并拦截环路 back -> main 与重复 mid
    b2 = make_expand_docs_middleware(RunConfig(max_doc_depth=2))(MarkdownAdapter().load(main))
    assert [u.title for u in b2.units] == ["main", "mid", "leaf#归因"]
    assert "root cause" in b2.units[2].content
    assert "ignore" not in b2.units[2].content
    assert "锚点切片" in b2.units[2].summary_note


def test_expand_docs_degrades_to_l1_when_exceeding_budget_and_isolates_images(
    tmp_path: Path,
) -> None:
    sub_dir = tmp_path / "sub"
    sub_dir.mkdir()
    (tmp_path / "chart.png").write_bytes(b"MAIN_PNG")
    (sub_dir / "chart.png").write_bytes(b"SUB_PNG")

    sub_md = sub_dir / "detail.md"
    sub_md.write_text(
        "# Sub Title\n![sub chart](./chart.png)\n\n" + ("long sentence. " * 60),
        encoding="utf-8",
    )

    main_md = tmp_path / "main.md"
    main_md.write_text("# Main\n![main chart](./chart.png)\n[sub](./sub/detail.md)\n", encoding="utf-8")

    # 先验证预算充足时两张同名 chart.png 在 PDF 中互不覆盖
    full_bundle = make_expand_docs_middleware(RunConfig(max_doc_depth=1))(
        MarkdownAdapter().load(main_md)
    )
    assert len(full_bundle.all_local_media) == 2
    html = pdf_output._render_body_html(full_bundle)
    assert "MAIN_PNG" != "SUB_PNG"
    assert html.count("data:image/png;base64,") == 2

    # 再验证预算受限时降级为 L1 大纲
    tight_bundle = make_expand_docs_middleware(
        RunConfig(max_doc_depth=1, budget=ContextBudget(max_appendix_chars=300))
    )(MarkdownAdapter().load(main_md))
    assert tight_bundle.units[1].fidelity == "L1"
    assert "L1 大纲降级" in tight_bundle.units[1].summary_note
